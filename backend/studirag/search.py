"""Vektor- und Volltextindex in LanceDB, hybride Suche (Vektor + BM25, per Reciprocal Rank Fusion).

Chunks speichern nur file_id, Seite, Überschrift und Text. Modul, Ordner und Dateiname
kommen beim Suchen aus SQLite: Umbenennen und Verschieben ändern den Index deshalb nie.
"""

import re
import sqlite3
import threading
import warnings
from collections import Counter
from datetime import timedelta
from itertools import zip_longest
from pathlib import Path

import lancedb
import numpy as np
import pyarrow as pa
from lancedb.rerankers import RRFReranker

from . import fach as fachpaket
from .storage import MEDIA, NotFound, Store

TABLE = "chunks"
# Deutsch und Englisch gemischt: kein sprachspezifisches Stemming und keine (englischen) Stoppwörter;
# ascii_folding (Standard) macht „Äquilibration“ und „Latane“ suchbar wie „aquilibration“/„Latané“
FTS_OPTIONS = {"stem": False, "remove_stop_words": False}
# Füllwörter fliegen aus der Volltext-Anfrage: Sonst trifft BM25 bei deutschen Fragen vor allem „die/der/wie“
# in deutschen Dokumenten und verdrängt in der Fusion die richtigen Treffer (Intel-Stack: 82 % → 91 % Treffer).
# Im Index bleiben sie; LanceDB kennt nur eine Stoppwort-Sprache, und eigene Listen fehlen in 0.25 (Intel-Mac).
STOPWORDS = set(
    """aber alle allem allen aller alles als also am an andere anderen auch auf aus bei beim bin bis bist da dabei damit
    dann das dass dazu dem den denen denn der deren des dessen deshalb die dies diese diesem diesen dieser dieses doch dort
    du durch ein eine einem einen einer eines einige er es etwa etwas für gibt hat hatte hatten haben hier ich ihm ihn
    ihnen ihr ihre im in ins ist ja je jede jedem jeden jeder jedes kann kein keine können könnte man mehr mich mit muss
    müssen nach nicht nichts noch nur ob oder oft ohne sehr sein seine sich sie sind so soll sollen sowie über um und uns
    unter viel viele vom von vor war waren warum was weil welche welchem welchen welcher welches wem wen wenn wer werden
    wie wieso wieviel wir wird wo wurde wurden zu zum zur zwischen
    a an and are as at be been but by can could did do does for from had has have how if into is it its many may more
    most much not of on or should than that the their them then there these they this to was were what when where which
    who why will with would you""".split()
)
CANDIDATES = 100  # je Suchart; RRF fusioniert längere Listen besser (gemessen: 20 → 88 %, 50/100 → 93 %)


class Index:
    def __init__(self, path: Path):
        self.db = lancedb.connect(path)
        self.lock = threading.Lock()  # Worker und API-Anfragen schreiben aus verschiedenen Threads
        self._handle = None  # ein gemeinsames Tabellenobjekt, damit alle Threads denselben Stand sehen
        self.generation = 0  # steigt bei reset(); Vektoren einer älteren Generation werden verworfen

    def _table(self):
        if self._handle is None:
            try:
                self._handle = self.db.open_table(TABLE)
            except ValueError:  # noch nichts indexiert
                return None
        return self._handle

    def reset(self) -> None:
        """Leert den Index (z. B. neues Embedding-Modell mit anderer Vektorlänge)."""
        with self.lock:
            if self._table() is not None:
                self.db.drop_table(TABLE)
            self._handle = None
            self.generation += 1

    def replace(self, file_id: int, chunks: list[dict], vectors: list[list[float]], generation: int) -> bool:
        """Ersetzt alle Chunks einer Datei. chunks: dicts mit page, heading, text.

        False, wenn der Index seit Beginn der Verarbeitung geleert wurde (Vektoren vom alten Modell).
        """
        data = pa.table(
            {
                "file_id": pa.array([file_id] * len(chunks), pa.int64()),
                "page": pa.array([c["page"] for c in chunks], pa.int32()),
                "heading": pa.array([c["heading"] for c in chunks], pa.string()),
                "text": pa.array([c["text"] for c in chunks], pa.string()),
                "vector": pa.array(vectors, pa.list_(pa.float32(), len(vectors[0]))),
            }
        )
        with self.lock:
            if generation != self.generation:
                return False
            table = self._table()
            if table is None:
                self._handle = self.db.create_table(TABLE, data)
                # create_fts_index ist ab 0.25 veraltet, der Nachfolger fehlt aber in 0.25 (Intel-Mac)
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", DeprecationWarning)
                    self._handle.create_fts_index("text", **FTS_OPTIONS)
                return True
            table.delete(f"file_id = {file_id}")
            table.add(data)
            return True

    def delete(self, file_ids: list[int]) -> None:
        with self.lock:
            table = self._table()
            if table is not None and file_ids:
                table.delete(f"file_id IN ({','.join(str(int(i)) for i in file_ids)})")

    def purge(self, conn: sqlite3.Connection) -> None:
        """Entfernt Chunks gelöschter Dateien (protokolliert per Trigger in deleted_files)."""
        ids = [r[0] for r in conn.execute("SELECT file_id FROM deleted_files")]
        if not ids:
            return
        self.delete(ids)
        with conn:
            conn.execute(f"DELETE FROM deleted_files WHERE file_id IN ({','.join('?' * len(ids))})", ids)

    def optimize(self) -> None:
        """Fasst kleine Fragmente zusammen und räumt alte Versionen weg (sonst wächst der Ordner bei jeder Änderung)."""
        with self.lock:
            table = self._table()
            if table is not None:
                table.optimize(cleanup_older_than=timedelta(minutes=1))

    def paragraph_chunks(self, file_ids: list[int] | None, paragraphs: list[str]) -> list[dict]:
        """Ein Abschnitt je Paragraph (Überschrift „… › § 573b …“), für Paragraphen, die die Suche nicht fand."""
        table = self._table()
        paragraphs = [p for p in paragraphs if fachpaket.PARAGRAPH.match(p)]  # landet im SQL: nur „§ 573b“-Form
        if table is None or not paragraphs or file_ids == []:
            return []
        where = "(" + " OR ".join(f"heading LIKE '{p} %' OR heading LIKE '%› {p} %'" for p in paragraphs) + ")"
        if file_ids is not None:
            where += f" AND file_id IN ({','.join(str(int(i)) for i in file_ids)})"
        first: dict[str | None, dict] = {}
        for row in table.search().where(where).limit(10_000).to_list():
            first.setdefault(paragraph_of(row["heading"]), row)
        return list(first.values())

    def file_chunks(self, file_id: int) -> list[dict]:
        """Alle Abschnitte einer Datei in Lesereihenfolge (für Karteikarten)."""
        table = self._table()
        if table is None:
            return []
        query = table.search().where(f"file_id = {int(file_id)}").select(["page", "heading", "text"])
        return query.limit(1_000_000).to_list()

    def vectors(self) -> tuple[np.ndarray, np.ndarray]:
        """file_id je Abschnitt und alle Vektoren (Sortiervorschläge; ~80 MB bei 20.000 Abschnitten)."""
        table = self._table()
        if table is None:
            return np.empty(0, np.int64), np.empty((0, 0), np.float32)
        data = table.search().select(["file_id", "vector"]).limit(1_000_000).to_arrow()
        return data["file_id"].to_numpy(), data["vector"].combine_chunks().flatten().to_numpy().reshape(len(data), -1)

    def count(self, file_id: int | None = None) -> int:
        table = self._table()
        if table is None:
            return 0
        return table.count_rows(f"file_id = {int(file_id)}" if file_id is not None else None)


    def query(self, text: str, vector: list[float], file_ids: list[int] | None, k: int) -> list[dict]:
        """Hybride Suche; file_ids=None durchsucht alles. Vektoren werden exakt verglichen (kein ANN-Index)."""
        # shortcut: exakte Vektorsuche reicht für einige zehntausend Chunks; darüber einen IVF-Index anlegen
        table = self._table()
        if table is None or file_ids == []:
            return []
        terms = " ".join(w for w in re.findall(r"\w+", text.lower()) if w not in STOPWORDS)
        if terms:
            q = table.search(query_type="hybrid").vector(vector).text(terms).rerank(RRFReranker())
        else:  # nur Füllwörter („Was ist das?“): Volltext brächte nur Rauschen
            q = table.search(vector)
        q = q.distance_type("cosine").limit(CANDIDATES)
        if file_ids is not None:
            q = q.where(f"file_id IN ({','.join(str(int(i)) for i in file_ids)})", prefilter=True)
        # ohne .select(): sonst warnt Lance bei jeder Suche über fehlende Score-Spalten
        rows = q.to_list()[:k]
        for row in rows:  # einheitlicher Score, auch ohne Volltextteil
            row.setdefault("_relevance_score", 1 - row.get("_distance", 1))
        return rows


def paragraph_of(heading: str) -> str | None:
    """„Mietrecht (BGB …) › § 573b Teilkündigung …“ → „§ 573b“."""
    m = re.match(r"(§ \d+[a-z]*) ", heading.split(" › ")[-1])
    return m and m[1]


def with_paragraphs(index: "Index", rows: list[dict], ranked: list[str], file_ids: list[int] | None, k: int) -> list[dict]:
    """Feste Plätze: die besten Treffer der hybriden Suche, dahinter die meistgewählten Paragraphen des Fachpakets.

    Bei k=5 sind es 3 + 2. Gemessen (23.11.2026): Eine gemeinsame Rangliste (RRF) half bei Laienfragen
    (Top 5: 12 → 19/30), drückte aber Lehrbuchfragen von 39 auf 13/40, weil die Beispielfragen aus einem
    Anwaltsforum stammen. Mit festen Plätzen: Laienfragen 19/30, Lehrbuchfragen 40/40.
    Für einen gewählten Paragraphen nimmt Vivi seinen besten Abschnitt aus der Suche, sonst den ersten im Modul.
    """
    votes = max(1, 2 * k // 5)
    chosen = rows[: k - votes]
    have = {paragraph_of(r["heading"]) for r in chosen}
    wanted = [p for p in ranked[: 2 * k] if p not in have]
    found = {paragraph_of(r["heading"]) for r in rows}
    best = {}
    for row in rows + index.paragraph_chunks(file_ids, [p for p in wanted if p not in found]):
        row.setdefault("_relevance_score", 0.0)
        best.setdefault(paragraph_of(row["heading"]), row)
    chosen += [best[p] for p in wanted if p in best][:votes]
    picked = {id(r) for r in chosen}
    chosen += [r for r in rows if id(r) not in picked][: k - len(chosen)]  # zu wenige Paragraphen im Modul: Suche füllt auf
    return chosen


def label(name: str, page: int | None, heading: str) -> str:
    """„Skript.pdf, S. 4“, „Folien.pptx, Folie 7“, „Notizen.docx, Abschnitt „Power““."""
    if page is None:
        return f"{name}, Abschnitt „{heading.split(' › ')[-1]}“" if heading else name
    if Path(name).suffix.lower() in MEDIA:  # Seite = Minute + 1 (indexing.process_document)
        m = page - 1
        return f"{name}, ab {m // 60}:{m % 60:02d}:00" if m >= 60 else f"{name}, ab {m}:00"
    unit ={".pptx": "Folie", ".ppt": "Folie", ".xlsx": "Blatt", ".xls": "Blatt"}.get(Path(name).suffix.lower(), "S.")
    return f"{name}, {unit} {page}"


def scope_file_ids(store: Store, folder_id: int | None, file_ids: list[int] | None, anbieter: str | None) -> list[int] | None:
    """Dateien im Suchbereich, auch noch nicht eingelesene; None = alle. anbieter: nur für ihn freigegebene."""
    if folder_id is not None:
        allowed = store.file_ids_under(folder_id)
        file_ids = allowed if file_ids is None else sorted(set(file_ids) & set(allowed))
    if anbieter is not None:  # auch ohne Bereich: dann alle freigegebenen statt aller Dateien
        shared = store.shared_file_ids(anbieter)
        file_ids = shared if file_ids is None else sorted(set(file_ids) & set(shared))
    return file_ids


def search(
    store: Store, index: Index, embed, text: str, folder_id: int | None, k: int, file_ids: list[int] | None = None,
    fach: str | None = None, embed_model: str = "", anbieter: str | None = None, previous: str | None = None,
) -> list[dict]:
    """Sucht im Bereich, optional nur in ausgewählten, weiterhin durchsuchbaren Dateien.
    fach: Modul mit Fachpaket (z. B. „jura“); dann stimmen ähnliche Beispielfragen für Paragraphen mit (fach.py).
    anbieter: Die Ausschnitte gehen an diesen Cloud-Anbieter, also nur für ihn freigegebene Dateien (None = lokal).
    previous: vorige Frage im Chat. Dann zwei Suchen, Treffer abwechselnd: mit ihr zusammen (Rückfrage „Und bei Milgram?“)
    und nur die neue Frage (Themenwechsel). Nur zusammen fand nach einem Themenwechsel 40 statt 49 von 55 Stellen
    in den Top 5, abwechselnd 47; Rückfragen unverändert 16/18 (30.12.2026)."""
    if file_ids:
        file_ids = [r[0] for r in store.conn.execute(
            f"SELECT id FROM files WHERE status = 'done' AND id IN ({','.join('?' * len(file_ids))})", file_ids,
        )]
    file_ids = scope_file_ids(store, folder_id, file_ids, anbieter)
    if file_ids == []:
        return []  # Niemals auf den ganzen Bestand ausweichen, auch nicht nach Löschen/Verschieben.
    queries = [f"{previous}\n{text}", text] if previous else [text]
    found = []
    for query, vector in zip(queries, embed(queries)):
        ranked = fachpaket.votes(fach, vector, embed_model) if fach else []
        rows = index.query(query, vector, file_ids, CANDIDATES if ranked else k)
        found.append(with_paragraphs(index, rows, ranked, file_ids, k) if ranked else rows)
    unique = {(r["file_id"], r["text"]): r for pair in zip_longest(*found) for r in pair if r is not None}
    rows = list(unique.values())[:k]
    results = []
    for row in rows:
        try:
            file, path = store.file(row["file_id"])
        except NotFound:  # gelöscht, Chunks noch nicht entfernt
            continue
        module, *folders = path.parent.relative_to(store.root).parts
        results.append(
            {
                "file_id": row["file_id"],
                "file": file["name"],
                "module": module,
                "folder": "/".join(folders),
                "page": row["page"],
                "heading": row["heading"],
                "label": label(file["name"], row["page"], row["heading"]),
                "text": row["text"],
                "score": row["_relevance_score"],
            }
        )
    return results


SAMPLE = 20  # Abschnitte je Datei, gleichmäßig verteilt: reicht fürs Thema und bleibt auch bei Lehrbüchern schnell
# Dateiart → Stichwörter im Ordnernamen (Standardordner neuer Module und übliche andere Namen). Notizen vor Paper,
# weil Mitschriften oft ein Datum im Namen tragen. Der Inhalt taugt dafür nicht: Paper und Folien zum selben Thema
# sind sich ähnlicher als zwei Paper (gemessen an den Testdaten: 0–2 von 15 richtige Ordner).
KINDS = [
    (re.compile(rf"\.({'|'.join(s[1:] for s in MEDIA)})$", re.I), ("aufnahme", "aufzeichnung", "audio", "recording")),
    (re.compile(r"\.pptx?$|^vl\s?\d|vorlesung|folien|slides|lecture", re.I), ("folie", "vorlesung", "slides")),
    (re.compile(r"\.(md|markdown|txt|docx?)$|mitschrift|notiz|tafel", re.I), ("notiz", "mitschrift", "notes")),
    (re.compile(r"(?<!\d)(19|20)\d\d(?!\d)|review|paper|article|journal", re.I), ("paper", "literatur", "artikel", "studie", "text")),
]


def suggest(store: Store, index: Index, file_ids: list[int]) -> dict[int, list[int]]:
    """Wohin gehören lose Dateien? file_id → die zwei besten Ordner. Modul nach dem Inhalt, Ordner darin nach der Dateiart.

    Modul = dessen Abschnitte der Datei am nächsten kommen (Mittel der 3 nächsten je Stichprobe), minus dem
    Grundrauschen des Moduls: Ein Einführungslehrbuch ähnelt allem und zöge sonst jede Datei an (Testdaten, jede Datei
    einzeln herausgenommen: ohne Abzug 2/15 richtig, mit 9/15, unter den ersten zwei 13/15; ohne das Lehrbuch 13/14).
    """
    tree = store.tree()
    parent = {f["id"]: f["parent_id"] for f in tree["folders"]}

    def module(folder_id: int) -> int:
        while parent[folder_id] is not None:
            folder_id = parent[folder_id]
        return folder_id

    file_module = {f["id"]: module(f["folder_id"]) for f in tree["files"]}
    ids, vectors = index.vectors()
    chunk_module = np.array([file_module.get(int(i), -1) for i in ids])  # -1: gelöscht, Chunks noch da
    modules = sorted(set(chunk_module.tolist()) - {-1, tree["inbox"]})
    if not modules:
        return {}
    vectors = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)

    def closeness(rows: np.ndarray, m: int) -> float:
        sims = vectors[rows] @ vectors[chunk_module == m].T
        return float(np.sort(sims, axis=1)[:, -3:].mean())

    rng = np.random.default_rng(0)  # fest, damit der Vorschlag nicht bei jedem Laden wechselt
    noise = {}
    for m in modules:
        others = np.flatnonzero((chunk_module != m) & np.isin(chunk_module, modules))
        noise[m] = closeness(rng.choice(others, min(200, len(others)), replace=False), m) if len(others) else 0.0

    names = {f["id"]: f["name"] for f in tree["files"]}
    result = {}
    for file_id in file_ids:
        own = np.flatnonzero(ids == file_id)
        if not len(own):
            continue
        sample = own[np.linspace(0, len(own) - 1, min(SAMPLE, len(own))).round().astype(int)]
        ranked = sorted(modules, key=lambda m: closeness(sample, m) - noise[m], reverse=True)
        result[file_id] = [_folder_in(m, names[file_id], tree) for m in ranked[:2]]
    return result


def _folder_in(module_id: int, name: str, tree: dict) -> int:
    children = {f["id"]: f["name"].casefold() for f in tree["folders"] if f["parent_id"] == module_id}
    kind = next((words for pattern, words in KINDS if pattern.search(name)), ())  # die erste passende Art entscheidet
    match = next((i for i, n in children.items() if any(w in n for w in kind)), None)
    if match is not None:
        return match
    # sonst dorthin, wo schon die meisten Dateien mit derselben Endung liegen; sonst ins Modul selbst
    suffix = Path(name).suffix.lower()
    same = Counter(f["folder_id"] for f in tree["files"] if f["folder_id"] in children and Path(f["name"]).suffix.lower() == suffix)
    return same.most_common(1)[0][0] if same else module_id
