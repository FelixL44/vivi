"""Indexierung im Hintergrund.

Ablauf je Datei: Docling liest sie in einem Kindprozess (Absturz oder Speicherleck reißt die App
nicht mit), zerlegt sie in Chunks, Ollama berechnet Embeddings, LanceDB speichert sie.
Die Warteschlange ist die Spalte files.status, sie überlebt also Neustarts.
"""

import importlib.util
import json
import logging
import multiprocessing
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import Executor, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from io import BytesIO
from typing import BinaryIO
from pathlib import Path

from .db import connect
from .providers import EmbedderUnavailable
from .search import Index
from .storage import MEDIA, NotFound, Store, file_sha256

log = logging.getLogger("studirag.indexing")

TOKENIZER = "BAAI/bge-m3"  # zählt Tokens so wie das Embedding-Modell
# Spracherkennung für Aufnahmen. Gemessen 25.11.2026 auf dem M5, nur CPU, int8: 3,1× Echtzeit, 1 GB RAM;
# „small“ 4× Echtzeit, verhörte aber Namen („Judy Zollemann“ statt Judith Solomon)
WHISPER = "large-v3-turbo"
MINUTE = re.compile(r"Zeit (\d+):(\d\d):00")  # Überschrift je Minute im Transkript, wie bei YouTube-Transkripten
MAX_TOKENS = 500  # Spezifikation: ca. 500–800; 500 und 800 treffen gleich gut, 500 hält Chat-Prompts kürzer
OVERLAP_CHARS = 300  # Ende des vorigen Chunks, wenn ein langer Abschnitt auf derselben Seite geteilt wird
EMBED_BATCH = 16
LEGACY_OFFICE = {".doc", ".ppt", ".xls"}
# Aufnahmen zuletzt: eine Vorlesung transkribiert auf dem i9 etwa so lange, wie sie dauert; Folien sollen nicht warten
MEDIA_LAST = "(" + " OR ".join(f"lower(name) LIKE '%{s}'" for s in sorted(MEDIA)) + ")"


class IndexingError(Exception):
    """Problem mit einer einzelnen Datei; die Meldung sieht die Nutzerin."""


class SetupMissing(Exception):
    """Lesemodelle fehlen; die Indexierung pausiert, bis die Einrichtung gelaufen ist."""


def models_dir() -> Path:
    from docling.datamodel.settings import settings

    return settings.cache_dir / "models"


# --- Läuft im Kindprozess ----------------------------------------------------

_tools = None


def _load_tools():
    global _tools
    if _tools is None:
        from docling.chunking import HybridChunker
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import OcrMacOptions, PdfPipelineOptions, RapidOcrOptions
        from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption
        from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer

        if not models_dir().exists():
            raise SetupMissing("Die Lesemodelle fehlen. Bitte einmal die Einrichtung ausführen: uv run studirag --setup")
        # macOS: Apples Texterkennung (lokal, sehr gut bei Umlauten)
        # shortcut: anderswo RapidOCR, das Umlaute schlechter erkennt; für Windows ggf. EasyOCR (de/en) nachrüsten
        ocr = OcrMacOptions(lang=["de-DE", "en-US"]) if sys.platform == "darwin" else RapidOcrOptions()
        options = PdfPipelineOptions(artifacts_path=models_dir(), ocr_options=ocr, document_timeout=1800)
        # Intel-Mac: ohne docling-parse (pyproject, override-dependencies) liest Docling PDFs mit pypdfium2
        backend = {}
        if importlib.util.find_spec("docling_parse") is None:
            from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend

            backend = {"backend": PyPdfiumDocumentBackend}
        converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=options, **backend),
                InputFormat.IMAGE: ImageFormatOption(pipeline_options=options, **backend),
            }
        )
        try:
            tokenizer = HuggingFaceTokenizer.from_pretrained(TOKENIZER, max_tokens=MAX_TOKENS)
        except OSError:
            raise SetupMissing("Der Tokenizer fehlt. Bitte einmal die Einrichtung ausführen: uv run studirag --setup") from None
        # merge_peers=False: Docling würde sonst über Seitengrenzen hinweg zusammenfassen → falsche Seitenzahl
        _tools = converter, HybridChunker(tokenizer=tokenizer, merge_peers=False), tokenizer
    return _tools


_whisper = None


def _whisper_model():
    global _whisper
    if _whisper is None:
        import psutil
        from faster_whisper import WhisperModel

        try:  # alle echten Kerne: faster-whisper nimmt sonst nur 4, der i9 hat 8
            _whisper = WhisperModel(WHISPER, device="cpu", compute_type="int8", cpu_threads=psutil.cpu_count(logical=False) or 4, local_files_only=True)
        except Exception:
            log.exception("Spracherkennung nicht ladbar")
            raise IndexingError("Für Aufnahmen fehlt die Spracherkennung. Bitte die Einrichtung noch einmal ausführen (Einrichten.command).") from None
    return _whisper


_spoken_lock = threading.Lock()


def transcribe_question(audio: BinaryIO) -> str:
    """Eingesprochene Chat-Frage → Text, lokal im App-Prozess (der Lese-Kindprozess kann gerade lange beschäftigt sein).
    shortcut: das Modell (~1 GB) bleibt nach dem ersten Mal geladen; wird der RAM auf dem i9 knapp, nach Leerlauf freigeben."""
    with _spoken_lock:
        model = _whisper_model()
        try:
            segments, _ = model.transcribe(audio, language="de", vad_filter=True, condition_on_previous_text=False)
            text = " ".join(t for seg in segments if (t := seg.text.strip()))
        except Exception:
            log.exception("Eingesprochene Frage nicht lesbar")
            raise IndexingError("Die Aufnahme konnte nicht gelesen werden. Bitte noch einmal versuchen.") from None
    if not text:
        raise IndexingError("Ich habe nichts verstanden. Sprich bitte noch einmal.")
    return text


def _local_segments(path: Path, report):
    """(Start, Text) aus der lokalen Spracherkennung, als Generator (Fortschritt je Segment)."""
    # VAD überspringt Pausen; ohne Bezug auf den vorigen Satz verfängt sich Whisper bei langen Aufnahmen nicht in Wiederholungen
    segments, info = _whisper_model().transcribe(str(path), vad_filter=True, condition_on_previous_text=False)
    for seg in segments:
        report(min(seg.end / max(info.duration, 1), 1))
        yield seg.start, seg.text


def transcribe(path: Path, progress: Path, groq_key: str | None = None) -> str:
    """Aufnahme → Markdown mit einer Überschrift je Minute; lokal oder (nur mit groq_key) über Groq.
    Schreibt den Fortschritt laufend nach progress: {"anteil": 0–1, "wartet_s": Sekunden bis zum nächsten Versuch}."""

    def report(share: float, wait: int | None = None) -> None:
        progress.write_text(json.dumps({"anteil": round(share, 3), "wartet_s": wait}))

    blocks, minute, words = [f"# {path.stem}"], None, []
    try:
        if groq_key:
            from . import groq

            segments = groq.segments(path, report, groq_key)
        else:
            segments = _local_segments(path, report)
        for start, text in segments:
            if not (text := text.strip()):
                continue
            if (current := int(start) // 60) != minute:
                if words:
                    blocks.append(" ".join(words))
                minute, words = current, []
                blocks.append(f"## Zeit {current // 60:02d}:{current % 60:02d}:00")
            words.append(text)
    except IndexingError:
        raise
    except Exception:
        log.exception("Transkription von %s fehlgeschlagen", path)
        raise IndexingError("Die Aufnahme konnte nicht gelesen werden. Vielleicht ist sie beschädigt oder hat keine Tonspur.") from None
    if not words:
        raise IndexingError("In der Aufnahme wurde keine Sprache erkannt.")
    return "\n\n".join([*blocks, " ".join(words)]) + "\n"


def _convert(converter, path: Path, progress: Path, groq_key: str | None):
    from docling.backend.docx.drawingml.utils import get_libreoffice_cmd
    from docling.datamodel.base_models import ConversionStatus, DocumentStream

    suffix = path.suffix.lower()
    if suffix in LEGACY_OFFICE and get_libreoffice_cmd() is None:
        raise IndexingError(
            "Alte Office-Datei: Zum Durchsuchen bitte LibreOffice installieren (libreoffice.org) "
            "oder die Datei in Word/PowerPoint/Excel im neuen Format (.docx/.pptx/.xlsx) speichern."
        )
    source: Path | DocumentStream = path
    if suffix in MEDIA:  # das Transkript wird wie eine Markdown-Datei gelesen und mit ihr gecacht
        source = DocumentStream(name=path.stem + ".md", stream=BytesIO(transcribe(path, progress, groq_key).encode()))
    elif suffix == ".txt":  # Docling kennt kein reines Textformat; Markdown passt
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")  # ältere Windows-Textdateien
        source = DocumentStream(name=path.stem + ".md", stream=BytesIO(text.encode()))
    try:
        result = converter.convert(source, raises_on_error=False)
    except Exception:
        log.exception("Docling konnte %s nicht lesen", path)
        result = None
    if result is None or result.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
        raise IndexingError("Die Datei konnte nicht gelesen werden. Vielleicht ist sie beschädigt oder passwortgeschützt.")
    if result.status == ConversionStatus.PARTIAL_SUCCESS:
        log.warning("Nur teilweise gelesen: %s (%s)", path, [e.error_message for e in result.errors])
    return result.document


def _tail(text: str) -> str:
    tail = text[-OVERLAP_CHARS:]
    cut = tail.find(". ")  # an einer Satzgrenze beginnen, wenn möglich
    return tail[cut + 2 :] if 0 <= cut < len(tail) - 2 else tail


def process_document(path: str, sha: str, cache_dir: str, groq_key: str | None = None) -> list[dict]:
    """Liest eine Datei und zerlegt sie in Chunks {page, heading, text}. Ergebnis von Docling wird je Hash gecacht.
    groq_key: nur bei Aufnahmen, die sie ausdrücklich über Groq abschreiben lassen will."""
    from docling_core.types.doc import DoclingDocument, ImageRefMode

    converter, chunker, tokenizer = _load_tools()
    cache = Path(cache_dir) / f"{sha}.json"
    if cache.exists():
        doc = DoclingDocument.load_from_json(cache)
    else:
        cache.parent.mkdir(parents=True, exist_ok=True)
        doc = _convert(converter, Path(path), cache.with_suffix(".progress"), groq_key)
        part = cache.with_suffix(".part")
        doc.save_as_json(part, image_mode=ImageRefMode.PLACEHOLDER)
        os.replace(part, cache)

    # Kleine Stücke zusammenfassen, aber nur innerhalb derselben Seite und desselben Abschnitts
    pieces: list[list] = []  # [seite, überschriften, text]
    for ch in chunker.chunk(doc):
        pages = sorted({p.page_no for item in ch.meta.doc_items for p in item.prov})
        page, headings = (pages[0] if pages else None), (ch.meta.headings or [])
        last = pieces[-1] if pieces else None
        if last and last[:2] == [page, headings] and tokenizer.count_tokens(f"{last[2]}\n{ch.text}") <= MAX_TOKENS:
            last[2] += f"\n{ch.text}"
        else:
            pieces.append([page, headings, ch.text])

    chunks, prev = [], None
    for page, headings, text in pieces:
        body = text
        if prev and prev[:2] == (page, headings):
            # Überlappung nur innerhalb einer Seite: sonst zeigte das Zitat auf die falsche Seite
            body = f"…{_tail(prev[2])}\n{text}"
        chunks.append({"page": page, "heading": " › ".join(headings), "text": "\n".join([*headings, body])})
        prev = (page, headings, text)
    if Path(path).suffix.lower() in MEDIA:
        # Aufnahme: „Seite“ = Minute + 1, weil 0 in der Oberfläche als „keine Seite“ gälte (search.label, Viewer)
        for c in chunks:
            if m := MINUTE.search(c["heading"]):
                c["page"] = int(m[1]) * 60 + int(m[2]) + 1
    return chunks


def document_pages(cache: Path) -> list[dict]:
    """Text je Seite/Folie für die Ansicht von Office-Dateien; ohne Seiten (DOCX, Markdown) als Ganzes."""
    from docling_core.types.doc import DoclingDocument

    doc = DoclingDocument.load_from_json(cache)
    if not doc.pages:
        return [{"page": None, "text": doc.export_to_markdown()}]
    return [{"page": p, "text": doc.export_to_markdown(page_no=p)} for p in sorted(doc.pages)]


# --- Läuft in der App ----------------------------------------------------------


class Indexer:
    def __init__(
        self,
        db_path: Path,
        root: Path,
        cache_dir: Path,
        index: Index,
        embed: Callable[[list[str]], list[list[float]]],
        executor: Executor | None = None,  # Tests übergeben einen, der direkt im Prozess läuft
        track: Callable[..., object] = lambda *a, **k: None,  # Nutzungsdaten (telemetry.Tracker)
    ):
        self.db_path, self.root, self.cache_dir, self.index, self.embed = db_path, root, cache_dir, index, embed
        self.track = track
        self._executor = executor
        self.problem: str | None = None  # globales Hindernis (z. B. Ollama aus), sichtbar über /api/status
        self.first: list[int] = []  # Dateien aus dem Bereich ihrer letzten Frage: vor den anderen einlesen
        self.current: dict | None = None  # Aufnahme, die gerade transkribiert wird
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        conn = connect(self.db_path)
        with conn:  # App wurde mitten in einer Datei beendet → noch einmal
            conn.execute("UPDATE files SET status = 'pending' WHERE status = 'processing'")
        conn.close()
        self._thread = threading.Thread(target=self._loop, name="indexer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if isinstance(self._executor, ProcessPoolExecutor):
            _kill(self._executor)
        if self._thread:
            self._thread.join(timeout=10)

    def wake(self) -> None:
        self._wake.set()

    def transcription(self) -> dict | None:
        """Laufende Transkription für /api/status: Datei, erledigter Anteil, geschätzte Restzeit in Sekunden,
        bei Groq auch, wie lange Vivi wegen des Rate-Limits wartet."""
        current = self.current
        if current is None:
            return None
        try:
            state = json.loads(current["progress"].read_text())
        except (OSError, ValueError):  # Kindprozess hat noch nichts geschrieben (oder schreibt gerade)
            state = {"anteil": 0.0}
        share = float(state["anteil"])
        elapsed = time.monotonic() - current["started"]
        rest = round(elapsed * (1 - share) / share) if share >= 0.02 else None  # vorher wäre die Schätzung geraten
        return {"file_id": current["file_id"], "name": current["name"], "anteil": share, "rest_s": rest,
                "groq": current["groq"], "wartet_s": state.get("wartet_s")}

    def reindex_all(self) -> None:
        """Nach Wechsel des Embedding-Modells: Index leeren, alles neu einbetten (Docling-Cache spart das Lesen)."""
        self.index.reset()
        conn = connect(self.db_path)
        with conn:
            conn.execute("UPDATE files SET status = 'pending', error = NULL WHERE status IN ('done', 'error', 'processing')")
        conn.close()
        self.wake()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self.drain():
                self.index.optimize()
            self._wake.wait(timeout=15 if self.problem else None)  # bei Problem regelmäßig neu versuchen
            self._wake.clear()

    def drain(self) -> int:
        """Arbeitet alle wartenden Dateien ab; gibt die Anzahl verarbeiteter zurück."""
        conn = connect(self.db_path)
        done = pages = errors = 0
        started = time.monotonic()
        try:
            while not self._stop.is_set():
                first = f"id NOT IN ({','.join(str(int(i)) for i in self.first)})"
                with conn:
                    row = conn.execute(
                        f"""UPDATE files SET status = 'processing', error = NULL
                           WHERE id = (SELECT id FROM files WHERE status = 'pending' ORDER BY {MEDIA_LAST}, {first}, id LIMIT 1)
                           RETURNING id"""
                    ).fetchone()
                if row is None:
                    break
                try:
                    count, code = self._index_file(conn, row["id"])
                except (EmbedderUnavailable, SetupMissing) as e:
                    if self.problem is None:  # nur beim ersten Mal, nicht bei jedem neuen Versuch alle 15 s
                        self.track("error", code="lesemodelle_fehlen" if isinstance(e, SetupMissing) else "ollama_aus", ort="einlesen")
                    self.problem = str(e)
                    self._set(conn, row["id"], "pending", None)
                    break
                if code and self._stop.is_set():
                    break  # App wird beendet, siehe _set
                done += 1
                pages += count
                if code:
                    errors += 1
                    self.track("error", code=code, ort="einlesen")
        finally:
            conn.close()
        if done:
            self.track("indexing_done", dateien=done, seiten=pages, dauer_s=time.monotonic() - started, fehler=errors)
        return done

    def _index_file(self, conn, file_id: int) -> tuple[int, str | None]:
        """(gelesene Seiten, Fehlercode für die Nutzungsdaten oder None)."""
        try:
            row, path = Store(conn, self.root).file(file_id)
            generation = self.index.generation
            sha = file_sha256(path)
            progress = self.cache_dir / f"{sha}.progress"
            extra = {}  # nur wenn sie diese Aufnahme ausdrücklich über Groq abschreiben lassen will
            if row["transcribe_with"] == "groq" and path.suffix.lower() in MEDIA:
                from . import groq

                if not (key := groq.api_key(conn)):
                    raise IndexingError("Für Groq fehlt der API-Schlüssel (Einstellungen → Aufnahmen). Oder „Doch lokal abschreiben“.")
                extra["groq_key"] = key
            if path.suffix.lower() in MEDIA and not (self.cache_dir / f"{sha}.json").exists():
                self.current = {"file_id": file_id, "name": path.name, "progress": progress, "started": time.monotonic(), "groq": bool(extra)}
            try:
                chunks = self._pool().submit(process_document, str(path), sha, str(self.cache_dir), **extra).result()
                if job := self.current:  # „Seite“ einer Aufnahme = Minute + 1
                    self.track("recording_transcribed", weg="groq" if job["groq"] else "lokal", dauer_s=time.monotonic() - job["started"],
                               minuten=max((c["page"] or 0 for c in chunks), default=0))
            finally:
                self.current = None
                progress.unlink(missing_ok=True)
            if not chunks:
                raise IndexingError("Kein Text gefunden. Die Datei ist leer oder enthält nur Bilder ohne erkennbaren Text.")
            vectors: list[list[float]] = []
            for i in range(0, len(chunks), EMBED_BATCH):
                vectors += self.embed([c["text"] for c in chunks[i : i + EMBED_BATCH]])
            self.problem = None
            if conn.execute("SELECT 1 FROM files WHERE id = ? AND status = 'processing'", (file_id,)).fetchone() is None:
                return 0, None  # inzwischen gelöscht oder geändert; eine neue Datei mit derselben ID darf den Text nicht erben
            if not self.index.replace(file_id, chunks, vectors, generation):
                return 0, None  # Index wurde inzwischen geleert; reindex_all hat die Datei schon wieder eingereiht
            with conn:  # nur wenn diese Verarbeitung die Zeile noch besitzt (nicht gelöscht oder zurückgesetzt)
                updated = conn.execute(
                    "UPDATE files SET status = 'done', sha256 = ? WHERE id = ? AND status = 'processing'", (sha, file_id)
                ).rowcount
            if not updated:
                self.index.delete([file_id])
                return 0, None
            return len({c["page"] for c in chunks if c["page"] is not None}), None
        except NotFound:
            return 0, None  # inzwischen gelöscht
        except FileNotFoundError:
            self._set(conn, file_id, "error", "Die Datei wurde außerhalb der App verschoben oder gelöscht. Bitte im Bereich „Dateien“ oben rechts „⋯“ → „Neu einlesen“ wählen.")
            return 0, "einlesen_datei_fehlt"
        except IndexingError as e:
            self._set(conn, file_id, "error", str(e))
            return 0, "einlesen_lesefehler"
        except BrokenProcessPool:
            self._executor = None  # nächster Versuch mit frischem Kindprozess
            self._set(conn, file_id, "error", "Beim Lesen ist das Programm abgestürzt, vermutlich zu wenig Arbeitsspeicher. „Erneut versuchen“ startet einen neuen Versuch.")
            return 0, "einlesen_absturz"
        except (EmbedderUnavailable, SetupMissing):
            raise
        except Exception:
            log.exception("Indexierung von Datei %s fehlgeschlagen", file_id)
            self._set(conn, file_id, "error", "Unerwarteter Fehler beim Indexieren. Details stehen im Protokoll.")
            return 0, "einlesen_unerwartet"

    def _set(self, conn, file_id: int, status: str, error: str | None) -> None:
        if status == "error" and self._stop.is_set():
            return  # stop() bricht das Lesen ab, das ist kein Fehler der Datei: bleibt „processing“, start() liest sie erneut
        with conn:
            conn.execute("UPDATE files SET status = ?, error = ? WHERE id = ? AND status = 'processing'", (status, error, file_id))

    def _pool(self) -> Executor:
        if self._executor is None:
            self._executor = ProcessPoolExecutor(
                max_workers=1,
                mp_context=multiprocessing.get_context("spawn"),
                max_tasks_per_child=25,  # Docling gibt Speicher nicht vollständig frei; regelmäßig frischer Prozess
            )
        return self._executor


def _kill(pool: ProcessPoolExecutor) -> None:
    # shortcut: _processes ist privat, aber der einzige Weg, einen laufenden Docling-Job beim Beenden abzubrechen
    for process in list(getattr(pool, "_processes", {}).values()):
        process.terminate()
    pool.shutdown(wait=False, cancel_futures=True)


def setup_models() -> None:
    """Einmalige Einrichtung mit Internet: Lesemodelle und Tokenizer. Die Modelle in Ollama lädt Vivi danach in der App."""
    from docling.utils.model_downloader import download_models
    from huggingface_hub import snapshot_download

    print("Lade die Lesemodelle für PDFs und Bilder …")
    download_models(progress=True, with_code_formula=False, with_picture_classifier=False, with_rapidocr=sys.platform != "darwin")
    print("Lade den Tokenizer …")
    snapshot_download(TOKENIZER, allow_patterns=["tokenizer*", "sentencepiece*", "special_tokens_map.json", "config.json"])
    print("Lade die Spracherkennung für Aufnahmen (ca. 1,6 GB) …")
    from faster_whisper import download_model

    download_model(WHISPER)
    print("Fertig.")
