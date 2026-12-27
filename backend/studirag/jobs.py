"""Lokale Modellaufträge: Status und abgeschlossene Abschnitte bleiben in SQLite erhalten."""

import hashlib
import json
import logging
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from threading import Thread

from fastapi import APIRouter, Depends, FastAPI, Request

from . import fach
from .api import store
from .db import connect
from .providers import FOREIGN_SCRIPT, ProviderError, get_provider
from .search import label
from .settings import load
from .storage import Conflict, NotFound, Store, UserError
from .telemetry import error_code

log = logging.getLogger("studirag.jobs")
router = APIRouter(prefix="/api")
_one_at_a_time = threading.Lock()
INTERRUPTED = "Vivi wurde beendet. Bereits erstellte Ergebnisse bleiben erhalten. Du kannst den Auftrag erneut versuchen."


class JobInterrupted(UserError):
    pass


CANCELLED = "Abgebrochen. Bereits erstellte Ergebnisse bleiben erhalten. Du kannst den Auftrag später fortsetzen."


def recover(conn: sqlite3.Connection) -> None:
    with conn:
        conn.execute("UPDATE jobs SET status = 'interrupted', error = ? WHERE status IN ('waiting', 'running')", (INTERRUPTED,))
        # Fertige Karten-/Glossaraufträge tragen nichts mehr (Ergebnisse liegen in cards/glossary); ihre Hinweise
        # sollen wie früher nur bis zum Neustart stehen. Zusammenfassungen bleiben: der Entwurf hängt am Auftrag.
        conn.execute("DELETE FROM jobs WHERE status = 'done' AND kind IN ('cards', 'glossary')")


def stop(app: FastAPI) -> None:
    app.state.job_stop.set()
    conn = connect(app.state.db_path)
    try:
        recover(conn)
    finally:
        conn.close()


def _job(conn: sqlite3.Connection, job_id: str) -> dict:
    row = conn.execute("SELECT j.*, n.name AS note_name FROM jobs j LEFT JOIN files n ON n.id = j.note_id WHERE j.id = ?", (job_id,)).fetchone()
    if row is None:
        raise NotFound("Auftrag nicht gefunden.")
    return dict(row)


def start(app: FastAPI, kind: str, file: dict, module_id: int, count: int) -> dict:
    conn = connect(app.state.db_path)
    try:
        job_id = uuid.uuid4().hex
        with conn:
            conn.execute(
                "INSERT INTO jobs (id, kind, file_id, file, module_id, count, status, started) VALUES (?, ?, ?, ?, ?, ?, 'waiting', ?)",
                (job_id, kind, file["id"], file["name"], module_id, count, time.time()),
            )
        job = _job(conn, job_id)
    except sqlite3.IntegrityError:
        raise Conflict("Für diese Datei läuft bereits ein Auftrag dieser Art.") from None
    finally:
        conn.close()
    Thread(target=_run, args=(app, dict(job)), daemon=True).start()
    return job


def _status(conn: sqlite3.Connection, job: dict, status: str, error: str | None = None, created: int | None = None) -> bool:
    with conn:
        return bool(conn.execute(
            "UPDATE jobs SET status = ?, error = ?, created = COALESCE(?, created) WHERE id = ? AND attempt = ? AND status IN ('waiting', 'running')",
            (status, error, created, job["id"], job["attempt"]),
        ).rowcount)


def _run(app: FastAPI, job: dict) -> None:
    from . import cards, glossary, summaries

    place = {"cards": "karten", "glossary": "glossar", "summary": "zusammenfassung"}[job["kind"]]
    with _one_at_a_time:
        conn = connect(app.state.db_path)
        began = time.monotonic()
        try:
            if app.state.job_stop.is_set():
                _status(conn, job, "interrupted", INTERRUPTED)
                return
            if not _status(conn, job, "running"):
                return
            work = {"cards": cards.generate_cards, "glossary": glossary.generate_terms, "summary": summaries.generate_summary}[job["kind"]]
            created = work(app, job)
            if not _status(conn, job, "done", created=created):
                return
            seconds = time.monotonic() - began
            saved = _job(conn, job["id"])
            if job["kind"] == "cards":
                app.state.track(
                    "cards_generated", vorgeschlagen=saved["created"], erhalten=saved["received"],
                    gewuenscht=job["count"], dauer_s=seconds,
                )  # fmt: skip
            elif job["kind"] == "glossary":
                app.state.track("glossary_generated", anzahl=saved["created"], erhalten=saved["received"], dauer_s=seconds)
            else:
                app.state.track("summary_generated", dauer_s=seconds)
        except JobInterrupted:
            _status(conn, job, "interrupted", INTERRUPTED)
        except (ProviderError, UserError) as e:
            _status(conn, job, "error", str(e))
            if isinstance(e, ProviderError):
                app.state.track("error", code=error_code(e), ort=place)
        except Exception:
            log.exception("Auftrag %s für Datei %s fehlgeschlagen", job["kind"], job["file_id"])
            _status(conn, job, "error", "Unerwarteter Fehler. Details stehen im Protokoll.")
            app.state.track("error", code="unerwartet", ort=place)
        finally:
            conn.close()


@router.get("/jobs")
def jobs(kind: str | None = None, s: Store = Depends(store)):
    rows = s.conn.execute(
        "SELECT j.id, j.kind, j.file_id, j.file, j.module_id, j.count, j.status, j.error, j.created, j.received, "
        "j.started, j.attempt, j.next_batch, j.total, j.note_id, n.name AS note_name "
        "FROM jobs j LEFT JOIN files n ON n.id = j.note_id WHERE (? IS NULL OR j.kind = ?) ORDER BY j.started DESC", (kind, kind),
    )
    return [dict(r) for r in rows]


@router.get("/jobs/{job_id}")
def get_job(job_id: str, s: Store = Depends(store)):
    return _job(s.conn, job_id)


@router.post("/jobs/{job_id}/retry")
def retry(job_id: str, request: Request, s: Store = Depends(store)):
    job = _job(s.conn, job_id)
    if job["status"] not in ("error", "interrupted"):
        raise Conflict("Dieser Auftrag läuft bereits oder ist schon fertig.")
    source_file(s, job)
    try:
        with s.conn:
            changed = s.conn.execute(
                "UPDATE jobs SET status = 'waiting', error = NULL, attempt = attempt + 1, started = ? WHERE id = ? AND attempt = ? AND status IN ('error', 'interrupted')",
                (time.time(), job_id, job["attempt"]),
            ).rowcount
            if not changed:
                raise Conflict("Dieser Auftrag wurde bereits erneut gestartet.")
    except sqlite3.IntegrityError:
        raise Conflict("Für diese Datei läuft bereits ein anderer Auftrag dieser Art.") from None
    job = _job(s.conn, job_id)
    Thread(target=_run, args=(request.app, dict(job)), daemon=True).start()
    return job


@router.post("/jobs/{job_id}/cancel")
def cancel(job_id: str, s: Store = Depends(store)):
    """Der Worker merkt es spätestens nach der laufenden Modellanfrage (active()); deren Ergebnis wird verworfen."""
    with s.conn:
        if not s.conn.execute(
            "UPDATE jobs SET status = 'interrupted', error = ? WHERE id = ? AND status IN ('waiting', 'running')", (CANCELLED, job_id),
        ).rowcount:
            _job(s.conn, job_id)  # 404, falls es ihn nicht gibt
            raise Conflict("Dieser Auftrag läuft nicht mehr.")
    return _job(s.conn, job_id)


@router.delete("/jobs/{job_id}")
def remove(job_id: str, s: Store = Depends(store)):
    """Hinweis ausblenden; erstellte Karten, Begriffe und gespeicherte Notizen bleiben."""
    with s.conn:
        if not s.conn.execute("DELETE FROM jobs WHERE id = ? AND status NOT IN ('waiting', 'running')", (job_id,)).rowcount:
            _job(s.conn, job_id)
            raise Conflict("Ein laufender Auftrag lässt sich nicht ausblenden. Bitte zuerst abbrechen.")
    return {"ok": True}


BATCH_CHARS = 7000  #~1.800 Tokens Unterlagen je Anfrage; mehr macht es auf dem Intel-Mac sehr langsam


def indexed_file(s: Store, file_id: int) -> dict:
    file, _ = s.file(file_id)
    if file["status"] != "done":
        raise Conflict("Die Datei ist noch nicht eingelesen. Das geht erst, wenn sie durchsuchbar ist.")
    return dict(file)


def learning_model(settings: dict) -> str:
    """Modell für Karteikarten, Glossar und Abfragen: gründlicher als das schnelle Chat-Modell."""
    model = settings["cards_model"] or settings["chat_model"]
    if not model:
        raise UserError("Bitte zuerst in den Einstellungen ein Modell auswählen.")
    return model


def sections(file_name: str, batch: list[dict]) -> str:
    return "\n\n".join(f"[{n}] {label(file_name, c['page'], c['heading'])}\n{c['text']}" for n, c in enumerate(batch, 1))


def batches(chunks: list[dict]) -> list[list[dict]]:
    found, current, size = [], [], 0
    for chunk in chunks:
        for offset in range(0, len(chunk["text"]), BATCH_CHARS):
            part = {**chunk, "text": chunk["text"][offset:offset + BATCH_CHARS]}
            if current and size + len(part["text"]) > BATCH_CHARS:
                found.append(current)
                current, size = [], 0
            current.append(part)
            size += len(part["text"])
    return found + ([current] if current else [])


def pick_evenly(items: list, wanted: int) -> list:
    """Abschnitte gleichmäßig über die Datei verteilt, damit nicht nur der Anfang drankommt."""
    if wanted >= len(items):
        return items
    if wanted == 1:
        return [items[len(items) // 2]]
    indices = sorted({round(i * (len(items) - 1) / (wanted - 1)) for i in range(wanted)})
    return [items[i] for i in indices]


def source_file(s: Store, job: dict) -> dict:
    if job["file_id"] is None:
        raise NotFound("Die Quelldatei wurde gelöscht. Bereits erstellte Ergebnisse bleiben erhalten.")
    file = indexed_file(s, job["file_id"])
    if s.module_of(file["folder_id"]) != job["module_id"]:
        raise Conflict("Die Datei liegt jetzt in einem anderen Modul. Bitte dort einen neuen Auftrag starten.")
    return file


def active(app: FastAPI, conn: sqlite3.Connection, job: dict) -> None:
    current = conn.execute("SELECT attempt, status FROM jobs WHERE id = ?", (job["id"],)).fetchone()
    if app.state.job_stop.is_set() or current is None or current["attempt"] != job["attempt"] or current["status"] != "running":
        raise JobInterrupted(INTERRUPTED)


def prepare(app: FastAPI, conn: sqlite3.Connection, job: dict, per_batch: int | None = None) -> tuple[list[list[dict]], dict]:
    active(app, conn, job)
    job["_file_sha"] = source_file(Store(conn, app.state.modules_dir), job)["sha256"]
    chunks = app.state.index.file_chunks(job["file_id"])
    digest = hashlib.sha256(json.dumps(chunks, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    if job["source_hash"] is not None and job["source_hash"] != digest:
        raise Conflict("Die eingelesenen Inhalte der Datei haben sich geändert. Bitte einen neuen Auftrag starten.")
    picked = batches(chunks)
    if per_batch is not None:
        picked = pick_evenly(picked, -(-job["count"] // per_batch))
    if not picked:
        raise UserError("In dieser Datei wurde kein Text gefunden.")
    with conn:
        active(app, conn, job)
        if not conn.execute(
            "UPDATE jobs SET total = ?, source_hash = ? WHERE id = ? AND attempt = ? AND status = 'running'",
            (len(picked), digest, job["id"], job["attempt"]),
        ).rowcount:
            raise JobInterrupted(INTERRUPTED)
    return picked, load(conn)


def checkpoint(app: FastAPI, conn: sqlite3.Connection, job: dict, batch: int, created: int, received: int) -> None:
    active(app, conn, job)
    if source_file(Store(conn, app.state.modules_dir), job)["sha256"] != job["_file_sha"]:
        raise Conflict("Die Datei wurde während des Auftrags neu eingelesen. Bitte einen neuen Auftrag starten.")
    conn.execute(
        "UPDATE jobs SET next_batch = ?, created = created + ?, received = received + ? WHERE id = ?",
        (batch + 1, created, received, job["id"]),
    )


def studentin(app: FastAPI, conn: sqlite3.Connection, job: dict) -> str:
    """Fach des Moduls der Datei für die Prompts („Jura-Studentin“), sonst „Studentin“."""
    store = Store(conn, app.state.modules_dir)
    return fach.studentin(store, store.file(job["file_id"])[0]["folder_id"])


def over_file(
    app: FastAPI,
    job: dict,
    per_batch: int,
    prompt: str,
    schema: dict,
    key: str,
    save: Callable[[sqlite3.Connection, dict, dict], int],
) -> int:
    """Schickt gleichmäßig verteilte Abschnitte der Datei ans Modell; save(conn, eintrag, quell_abschnitt) speichert."""
    conn = connect(app.state.db_path)
    try:
        picked, settings = prepare(app, conn, job, per_batch)
        model = learning_model(settings)
        wanted = [job["count"] // len(picked) + (i < job["count"] % len(picked)) for i in range(len(picked))]
        provider, who = get_provider(settings), studentin(app, conn, job)
        for i in range(job["next_batch"], len(picked)):
            active(app, conn, job)
            batch, n = picked[i], wanted[i]
            messages = [{"role": "system", "content": prompt.format(n=n, studentin=who)}, {"role": "user", "content": sections(job["file"], batch)}]
            items = provider.complete_json(model, messages, schema).get(key, [])[:n]
            with conn:
                active(app, conn, job)
                created = 0
                for item in items:
                    if FOREIGN_SCRIPT.search(json.dumps(item, ensure_ascii=False)):
                        continue
                    number = item.get("abschnitt")
                    source = batch[number - 1] if type(number) is int and 1 <= number <= len(batch) else batch[0]
                    created += save(conn, item, source)
                checkpoint(app, conn, job, i, created, len(items))
        return _job(conn, job["id"])["created"]
    finally:
        conn.close()
