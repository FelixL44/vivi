"""Ablage: hält Ordnerbaum in SQLite und Dateien auf der Platte synchron.

Muster für jede Änderung: DB-Änderung und Dateisystem-Operation in einer Transaktion,
die Dateisystem-Operation zuletzt. Schlägt sie fehl, wird die DB zurückgerollt.
"""

import hashlib
import json
import os
import shutil
import sqlite3
import unicodedata
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

from send2trash import send2trash

from .providers import ANBIETER

trash = send2trash  # in Tests ersetzt, damit der echte Papierkorb sauber bleibt

DEFAULT_FOLDERS = ("Vorlesungsfolien", "Vorlesungsaufnahmen", "Paper", "Notizen")
INBOX = "Eingang"  # lose Dateien, bis sie einsortiert sind; liegt auf der Platte wie ein Modul neben den anderen
FORBIDDEN = set('/\\:*?"<>|')  # auch Windows-verbotene Zeichen, damit der Ordner portabel bleibt
# Aufnahmen (auch Videos der Vorlesung): beim Einlesen lokal transkribiert (indexing.transcribe)
MEDIA = {".mp3", ".m4a", ".wav", ".aac", ".ogg", ".opus", ".flac", ".mp4", ".m4v", ".mov", ".webm", ".mkv"}
# .doc/.ppt/.xls wandelt Docling selbst per LibreOffice um, falls installiert
SEARCHABLE = {
    ".pdf", ".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls",
    ".html", ".htm", ".md", ".markdown", ".txt", ".png", ".jpg", ".jpeg", *MEDIA,
}  # fmt: skip
EDITABLE = {".md", ".markdown", ".txt"}  # in Vivi bearbeitbar (Mitschreiben)


def status_for(name: str) -> str:
    """Startstatus einer neuen Datei: andere Formate werden gespeichert, aber nicht durchsucht."""
    return "pending" if Path(name).suffix.lower() in SEARCHABLE else "unsupported"


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


class UserError(Exception):
    status = 400


class NotFound(UserError):
    status = 404


class Conflict(UserError):
    status = 409


def is_ignored(name: str) -> bool:
    """Versteckte Dateien (.DS_Store) und Office-Sperrdateien (~$…) gehören nicht in die Ablage."""
    return name.startswith((".", "~$"))


def clean_name(name: str, fix: bool = False) -> str:
    """Prüft einen Namen; fix=True ersetzt verbotene Zeichen (für Uploads statt Ablehnung)."""
    # NFC, weil macOS Umlaute teils zerlegt (NFD) liefert und Vergleiche sonst scheitern
    name = unicodedata.normalize("NFC", name).strip()
    if fix:
        name = "".join("_" if c in FORBIDDEN or ord(c) < 32 else c for c in name).rstrip(". ")
    if (
        not name
        or name.startswith(".")
        or name.endswith(".")
        or len(name.encode()) > 255
        or any(c in FORBIDDEN or ord(c) < 32 for c in name)
    ):
        raise UserError(
            f"„{name}“ ist kein gültiger Name. Nicht erlaubt sind / \\ : * ? \" < > | "
            "sowie ein Punkt am Anfang oder Ende."
        )
    return name


def _same_content(a: Path, b: Path) -> bool:
    return a.is_file() and a.stat().st_size == b.stat().st_size and file_sha256(a) == file_sha256(b)


def _move(src: Path, dst: Path) -> None:
    # samefile erlaubt reine Groß/Klein-Umbenennung auf macOS/Windows; os.rename würde sonst überschreiben
    if dst.exists() and not os.path.samefile(src, dst):
        raise Conflict(f"„{dst.name}“ gibt es dort schon.")
    os.rename(src, dst)


class Store:
    def __init__(self, conn: sqlite3.Connection, root: Path):
        self.conn = conn
        self.root = root  # <Datenverzeichnis>/Module

    # --- Lesen ---------------------------------------------------------------

    def tree(self) -> dict:
        return {
            "inbox": self.inbox_id(),
            "folders": [
                {**r, "freigabe": json.loads(r["freigabe"]) if r["freigabe"] is not None else None}
                for r in map(dict, self.conn.execute("SELECT id, parent_id, name, chat_model, fach, freigabe FROM folders"))
            ],
            "files": [
                dict(r) for r in self.conn.execute("SELECT id, folder_id, name, size, status, error, transcribe_with FROM files")
            ],
        }

    def folder(self, folder_id: int) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM folders WHERE id = ?", (folder_id,)).fetchone()
        if row is None:
            raise NotFound("Ordner nicht gefunden.")
        return row

    def folder_path(self, folder_id: int | None) -> Path:
        if folder_id is None:
            return self.root
        names = self.conn.execute(
            """WITH RECURSIVE up(id, parent_id, name, depth) AS (
                   SELECT id, parent_id, name, 0 FROM folders WHERE id = ?
                   UNION ALL
                   SELECT f.id, f.parent_id, f.name, up.depth + 1 FROM folders f JOIN up ON f.id = up.parent_id)
               SELECT name FROM up ORDER BY depth DESC""",
            (folder_id,),
        ).fetchall()
        if not names:
            raise NotFound("Ordner nicht gefunden.")
        return self.root.joinpath(*(r["name"] for r in names))

    def file(self, file_id: int) -> tuple[sqlite3.Row, Path]:
        row = self.conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
        if row is None:
            raise NotFound("Datei nicht gefunden.")
        return row, self.folder_path(row["folder_id"]) / row["name"]

    def _descendants(self, folder_id: int) -> set[int]:
        rows = self.conn.execute(
            """WITH RECURSIVE down(id) AS (
                   SELECT ? UNION ALL SELECT f.id FROM folders f JOIN down ON f.parent_id = down.id)
               SELECT id FROM down""",
            (folder_id,),
        )
        return {r["id"] for r in rows}

    def inbox_id(self, create: bool = False) -> int | None:
        row = self.conn.execute("SELECT id FROM folders WHERE parent_id IS NULL AND name = ?", (INBOX,)).fetchone()
        if row or not create:
            return row and row["id"]
        return self.create_folder(None, INBOX, defaults=False)

    def module_of(self, folder_id: int) -> int:
        self.folder(folder_id)
        return self.conn.execute(
            """WITH RECURSIVE up(id, parent_id) AS (
                   SELECT id, parent_id FROM folders WHERE id = ?
                   UNION ALL SELECT f.id, f.parent_id FROM folders f JOIN up ON f.id = up.parent_id)
               SELECT id FROM up WHERE parent_id IS NULL""",
            (folder_id,),
        ).fetchone()["id"]

    def set_chat_model(self, folder_id: int, model: str | None) -> None:
        """Eigenes Chat-Modell für ein Modul; None = Standard aus den Einstellungen."""
        if self.folder(folder_id)["parent_id"] is not None:
            raise UserError("Ein eigenes Chat-Modell gibt es nur für ganze Module.")
        with self.conn:
            self.conn.execute("UPDATE folders SET chat_model = ? WHERE id = ?", (model or None, folder_id))

    def set_fach(self, folder_id: int, fach: str | None) -> None:
        """Fachpaket eines Moduls (z. B. „jura“); None = keins. Gesetze kopiert api.update_folder."""
        if self.folder(folder_id)["parent_id"] is not None:
            raise UserError("Ein Fach gibt es nur für ganze Module.")
        with self.conn:
            self.conn.execute("UPDATE folders SET fach = ? WHERE id = ?", (fach or None, folder_id))

    def set_freigabe(self, folder_id: int, anbieter: list[str] | None) -> None:
        """Anbieter, die Ausschnitte aus diesem Ordner bekommen dürfen; None = wie der Elternordner, [] = nur lokal."""
        self.folder(folder_id)
        if self.module_of(folder_id) == self.inbox_id():
            raise UserError("Der Eingang bleibt auf diesem Rechner. Sortiere die Dateien erst in ein Modul ein.")
        if anbieter is not None and not set(anbieter) <= ANBIETER.keys():
            raise UserError("Unbekannter Anbieter.")
        value = None if anbieter is None else json.dumps(sorted(set(anbieter)))
        with self.conn:
            self.conn.execute("UPDATE folders SET freigabe = ? WHERE id = ?", (value, folder_id))

    def effective_freigabe(self, folder_id: int) -> set[str]:
        """Wirksame Cloud-Freigabe eines Ordners: die nächste ausdrückliche Einstellung nach oben (Eingang immer lokal)."""
        if self.module_of(folder_id) == self.inbox_id():
            return set()
        cur: int | None = folder_id
        while cur is not None:
            row = self.folder(cur)
            if row["freigabe"] is not None:
                return set(json.loads(row["freigabe"]))
            cur = row["parent_id"]
        return set()

    def shared_file_ids(self, anbieter: str) -> list[int]:
        """Alle Dateien, die der Anbieter sehen darf: die nächste ausdrückliche Freigabe nach oben entscheidet."""
        rows = self.conn.execute(
            """WITH RECURSIVE down(id, freigabe) AS (
                   SELECT id, IFNULL(freigabe, '[]') FROM folders WHERE parent_id IS NULL AND name != ?
                   UNION ALL SELECT f.id, IFNULL(f.freigabe, down.freigabe) FROM folders f JOIN down ON f.parent_id = down.id)
               SELECT files.id FROM files JOIN down ON files.folder_id = down.id
               WHERE EXISTS (SELECT 1 FROM json_each(down.freigabe) WHERE value = ?)""",
            (INBOX, anbieter),
        )
        return [r["id"] for r in rows]

    def file_ids_under(self, folder_id: int) -> list[int]:
        """Alle Dateien eines Ordners oder Moduls, Unterordner eingeschlossen (Suchbereich)."""
        self.folder(folder_id)
        ids = self._descendants(folder_id)
        rows = self.conn.execute(f"SELECT id FROM files WHERE folder_id IN ({','.join('?' * len(ids))})", list(ids))
        return [r["id"] for r in rows]

    # --- Ordner und Module ---------------------------------------------------

    def create_folder(self, parent_id: int | None, name: str, defaults: bool = True) -> int:
        """parent_id=None legt ein Modul an, mit defaults=True inklusive Standardordnern."""
        name = clean_name(name)
        target = self.folder_path(parent_id) / name
        if target.exists():
            raise Conflict(f"„{name}“ gibt es dort schon.")
        try:
            with self.conn:
                folder_id = self._insert_folder(parent_id, name)
                target.mkdir()
                if parent_id is None and defaults:
                    for sub in DEFAULT_FOLDERS:
                        self._insert_folder(folder_id, sub)
                        (target / sub).mkdir()
        except sqlite3.IntegrityError:
            raise Conflict(f"„{name}“ gibt es dort schon.") from None
        return folder_id

    def _insert_folder(self, parent_id: int | None, name: str, freigabe: str | None = None) -> int:
        return self.conn.execute(
            "INSERT INTO folders (parent_id, name, freigabe) VALUES (?, ?, ?)", (parent_id, name, freigabe)
        ).lastrowid

    def update_folder(self, folder_id: int, name: str | None, parent_id: int | None) -> None:
        row = self.folder(folder_id)
        if folder_id == self.inbox_id():
            raise UserError(f"„{INBOX}“ ist für lose Dateien reserviert.")
        if parent_id is not None:
            if row["parent_id"] is None:
                raise UserError("Module können nicht verschoben werden.")
            self.folder(parent_id)
            if parent_id in self._descendants(folder_id):
                raise UserError("Ein Ordner kann nicht in sich selbst verschoben werden.")
        new_name = clean_name(name) if name is not None else row["name"]
        new_parent = parent_id if parent_id is not None else row["parent_id"]
        if new_parent is None and new_name.casefold() == INBOX.casefold():
            raise Conflict(f"„{INBOX}“ ist für lose Dateien reserviert. Bitte einen anderen Namen wählen.")
        src = self.folder_path(folder_id)
        dst = self.folder_path(new_parent) / new_name
        try:
            with self.conn:
                self.conn.execute(
                    "UPDATE folders SET name = ?, parent_id = ? WHERE id = ?", (new_name, new_parent, folder_id)
                )
                _move(src, dst)
        except sqlite3.IntegrityError:
            raise Conflict(f"„{new_name}“ gibt es dort schon.") from None

    def delete_folder(self, folder_id: int) -> None:
        path = self.folder_path(folder_id)
        with self.conn:
            self.conn.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
            self._prune_moodle_courses()
            trash(str(path))

    def _prune_moodle_courses(self) -> None:
        row = self.conn.execute("SELECT value FROM settings WHERE key = 'moodle_courses'").fetchone()
        if not row:
            return
        courses = json.loads(row[0])
        modules = {r["id"] for r in self.conn.execute("SELECT id FROM folders WHERE parent_id IS NULL")}
        kept = {k: v for k, v in courses.items() if v in modules}
        if kept != courses:
            self.conn.execute("UPDATE settings SET value = ? WHERE key = 'moodle_courses'", (json.dumps(kept),))

    # --- Dateien -------------------------------------------------------------

    def save_upload(self, folder_id: int | None, rel_path: str, data: BinaryIO, status: str | None = None,
                    on_create: Callable[[int], None] | None = None, deduplicate: bool = True) -> int | None:
        """Speichert eine hochgeladene Datei; rel_path darf Unterordner enthalten (Ordner-Upload).

        folder_id=None: der oberste Ordner in rel_path wird zum Modul (ohne Standardordner,
        die mitgebrachte Struktur hat Vorrang). Gibt None zurück, wenn die Datei bewusst
        übersprungen wird (.DS_Store, `..` usw.), und die vorhandene ID, wenn genau diese
        Datei dort schon liegt.
        """
        parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
        if not parts or any(is_ignored(p) for p in parts):
            return None
        *dirs, name = (clean_name(p, fix=True) for p in parts)
        if folder_id is None and not dirs:
            raise UserError("Einzelne Dateien bitte in ein Modul hochladen. Nur ganze Ordner werden zu einem neuen Modul.")
        if folder_id is not None:
            self.folder(folder_id)
        for d in dirs:
            # Get-or-create, weil ein Ordner-Upload in mehreren Anfragen ankommt
            row = self.conn.execute(
                "SELECT id FROM folders WHERE IFNULL(parent_id, 0) = IFNULL(?, 0) AND name = ?", (folder_id, d)
            ).fetchone()
            folder_id = row["id"] if row else self.create_folder(folder_id, d, defaults=False)
        assert folder_id is not None
        directory = self.folder_path(folder_id)
        part = directory / f".{name}.part"
        try:
            with open(part, "wb") as out:
                shutil.copyfileobj(data, out)
            # Ganzer Ordner noch einmal hineingezogen: Unverändertes nicht als „Name (2)“ doppelt ablegen und einlesen
            same = self.conn.execute("SELECT id, name FROM files WHERE folder_id = ? AND name = ?", (folder_id, name)).fetchone()
            if deduplicate and same and _same_content(directory / same["name"], part):
                if on_create is not None:
                    with self.conn:
                        on_create(same["id"])
                return same["id"]
            name = self._free_name(folder_id, directory, name)
            stat = part.stat()
            with self.conn:
                file_id = self._insert_file(folder_id, name, stat, status)
                if on_create is not None:
                    on_create(file_id)
                os.replace(part, directory / name)
        finally:
            part.unlink(missing_ok=True)
        return file_id

    def _insert_file(self, folder_id: int, name: str, stat: os.stat_result, status: str | None = None) -> int:
        return self.conn.execute(
            "INSERT INTO files (folder_id, name, size, mtime, status) VALUES (?, ?, ?, ?, ?)",
            (folder_id, name, stat.st_size, stat.st_mtime, status or status_for(name)),
        ).lastrowid

    def _free_name(self, folder_id: int, directory: Path, name: str) -> str:
        """Gleicher Name im Ordner → „Name (2).pdf“, wie Finders „Beide behalten“."""
        stem, suffix = Path(name).stem, Path(name).suffix
        candidate, n = name, 1
        while (directory / candidate).exists() or self.conn.execute(
            "SELECT 1 FROM files WHERE folder_id = ? AND name = ?", (folder_id, candidate)
        ).fetchone():
            n += 1
            candidate = f"{stem} ({n}){suffix}"
        return candidate

    def note_folder(self, folder_id: int) -> int:
        """Zielordner einer Mitschrift oder Zusammenfassung: in einem Modul dessen Ordner „Notizen“, falls vorhanden."""
        if self.folder(folder_id)["parent_id"] is None:
            notes = self.conn.execute("SELECT id FROM folders WHERE parent_id = ? AND name = 'Notizen'", (folder_id,)).fetchone()
            return notes["id"] if notes else folder_id
        return folder_id

    def create_note(self, folder_id: int, title: str, text: str | None = None,
                    on_create: Callable[[int], None] | None = None, deduplicate: bool = True) -> int:
        """Neue Mitschrift als Markdown-Datei; in einem Modul landet sie in dessen Ordner „Notizen“, falls es ihn gibt."""
        title = clean_name(title)
        folder_id = self.note_folder(folder_id)
        # Erst bei „Fertig“ einlesen: KI-Notizen vorher prüfen, leere Mitschriften enthalten nur den Titel.
        content = text if text is not None else f"# {title}\n\n"
        file_id = self.save_upload(folder_id, f"{title}.md", BytesIO(content.encode("utf-8")), status="done", on_create=on_create, deduplicate=deduplicate)
        assert file_id is not None  # nur versteckte Namen werden übersprungen, clean_name lässt keine zu
        return file_id

    def save_text(self, file_id: int, text: str, done: bool) -> None:
        """Speichert eine Mitschrift. Eingelesen wird erst mit done (beim Schließen), nicht bei jedem automatischen
        Speichern: das kostete auf dem Intel-Mac in der Vorlesung dauernd Rechenzeit. Schließt sie nicht (App beendet),
        findet der Abgleich beim nächsten Start das geänderte Datum und liest dann ein."""
        _, path = self.file(file_id)
        if path.suffix.lower() not in EDITABLE:
            raise UserError("Nur Notizen (.md, .txt) lassen sich in Vivi bearbeiten.")
        part = path.with_name(f".{path.name}.part")
        try:
            part.write_text(text, encoding="utf-8")
            with self.conn:
                if done:
                    stat = part.stat()  # os.replace behält das Datum, die Datenbank stimmt danach mit der Platte überein
                    self.conn.execute(
                        "UPDATE files SET size = ?, mtime = ?, status = 'pending', error = NULL WHERE id = ?",
                        (stat.st_size, stat.st_mtime, file_id),
                    )
                os.replace(part, path)
        finally:
            part.unlink(missing_ok=True)

    def update_file(self, file_id: int, name: str | None, folder_id: int | None) -> None:
        row, src = self.file(file_id)
        new_name = clean_name(name) if name is not None else row["name"]
        new_folder = folder_id if folder_id is not None else row["folder_id"]
        dst = self.folder_path(new_folder) / new_name
        try:
            with self.conn:
                self.conn.execute(
                    "UPDATE files SET name = ?, folder_id = ? WHERE id = ?", (new_name, new_folder, file_id)
                )
                if Path(new_name).suffix.lower() != Path(row["name"]).suffix.lower():
                    # anderer Dateityp → anders lesen (oder gar nicht)
                    self.conn.execute(
                        "UPDATE files SET status = ?, error = NULL, sha256 = NULL, transcribe_with = NULL WHERE id = ?",
                        (status_for(new_name), file_id),
                    )
                _move(src, dst)
        except sqlite3.IntegrityError:
            raise Conflict(f"„{new_name}“ gibt es dort schon.") from None

    def delete_file(self, file_id: int) -> None:
        _, path = self.file(file_id)
        with self.conn:
            self.conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
            trash(str(path))

    # --- Abgleich mit der Platte ---------------------------------------------

    def reconcile(self) -> None:
        """Übernimmt Änderungen, die außerhalb der App gemacht wurden (z. B. im Finder).

        Unveränderte Ordner und Dateien behalten ihre ID, damit der Index gültig bleibt. Im Finder umbenannte
        Ordner und verschobene oder umbenannte Dateien auch: Am Modul hängen Karteikarten, Glossar und Chats,
        an der Datei ihre Abschnitte im Index und die Quellen der Karten.
        """
        self.root.mkdir(parents=True, exist_ok=True)
        rows = {r["id"]: r for r in self.conn.execute("SELECT id, parent_id, name FROM folders")}

        def path_of(folder_id: int) -> tuple[str, ...]:
            r = rows[folder_id]
            return (path_of(r["parent_id"]) if r["parent_id"] else ()) + (r["name"],)

        paths = {i: path_of(i) for i in rows}
        disk_folders: set[tuple[str, ...]] = set()
        disk_files: dict[tuple[tuple[str, ...], str], Path] = {}
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if not is_ignored(d)]
            rel = tuple(unicodedata.normalize("NFC", p) for p in Path(dirpath).relative_to(self.root).parts)
            if not rel:
                continue  # lose Dateien direkt unter Module/ gehören zu keinem Modul
            disk_folders.add(rel)
            for f in filenames:
                if not is_ignored(f):
                    disk_files[(rel, unicodedata.normalize("NFC", f))] = Path(dirpath) / f

        with self.conn:
            old_files = {paths[r["folder_id"]] + (r["name"],) for r in self.conn.execute("SELECT folder_id, name FROM files")}
            _follow_renames(paths, disk_folders, old_files, {folder + (name,) for folder, name in disk_files})
            for folder_id, path in paths.items():
                if path[-1] != rows[folder_id]["name"]:
                    self.conn.execute("UPDATE folders SET name = ? WHERE id = ?", (path[-1], folder_id))
                if len(path) == 1 and path[0].casefold() == INBOX.casefold():
                    self.conn.execute("UPDATE folders SET freigabe = NULL WHERE id = ?", (folder_id,))
            db_folders = {p: i for i, p in paths.items()}
            for path, folder_id in db_folders.items():
                if path not in disk_folders:
                    self.conn.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
            self._prune_moodle_courses()
            for path in sorted(disk_folders - db_folders.keys(), key=len):
                parent = db_folders.get(path[:-1])
                # Im Finder verschoben oder nicht wiedererkannt: unter einem freigegebenen Ordner im Zweifel erst „nur lokal“
                freigabe = "[]" if parent is not None and self.effective_freigabe(parent) else None
                db_folders[path] = self._insert_folder(parent, path[-1], freigabe=freigabe)

            folder_paths = {i: p for p, i in db_folders.items() if p in disk_folders}
            files = self.conn.execute("SELECT id, folder_id, name, size, mtime, sha256 FROM files").fetchall()
            known = {(folder_paths[r["folder_id"]], r["name"]) for r in files}
            new = {key: path for key, path in disk_files.items() if key not in known}  # dazugekommen oder verschoben
            # shortcut: Dateien aus einem im Finder gelöschten Ordner sind hier schon per Kaskade weg und kommen als neue
            # zurück (Karten verlieren die Quelle); reicht, solange Ordner meist umbenannt statt aufgelöst werden
            moved = []
            for r in files:
                path = disk_files.get((folder_paths[r["folder_id"]], r["name"]))
                if path is None:
                    key = next((k for k, p in new.items() if _moved_here(p, k[1], r)), None)
                    if key is None:
                        self.conn.execute("DELETE FROM files WHERE id = ?", (r["id"],))
                    else:
                        moved.append((db_folders[key[0]], key[1], r["id"]))
                        del new[key]
                    continue
                stat = path.stat()
                if (stat.st_size, stat.st_mtime) != (r["size"], r["mtime"]):
                    self.conn.execute(
                        "UPDATE files SET size = ?, mtime = ? WHERE id = ?", (stat.st_size, stat.st_mtime, r["id"])
                    )
                    # Hash nur bei geändertem Datum/Größe; gleicher Inhalt (nur kopiert/berührt) → nicht neu indexieren
                    if file_sha256(path) != r["sha256"]:
                        self.conn.execute(
                            "UPDATE files SET status = ?, error = NULL, transcribe_with = NULL WHERE id = ?",
                            (status_for(r["name"]), r["id"]),
                        )
            # erst nach dem Löschen: der neue Name kann gerade frei geworden sein (z. B. nur Groß/Klein geändert)
            self.conn.executemany("UPDATE files SET folder_id = ?, name = ? WHERE id = ?", moved)
            for (folder, name), path in new.items():
                self._insert_file(db_folders[folder], name, path.stat())
            # Notiz mit Inhalt, aber nie „Fertig“ (z. B. KI-Notiz, Vivi vorher beendet): jetzt einlesen. Mitschriften
            # nur mit Titel bleiben außen vor, sie ergäben „Kein Text gefunden“ als Fehler.
            for r in self.conn.execute("SELECT id FROM files WHERE status = 'done' AND sha256 IS NULL").fetchall():
                _, path = self.file(r["id"])
                if path.suffix.lower() in EDITABLE and path.is_file() and any(
                    line.strip() and not line.startswith("#") for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
                ):
                    self.conn.execute("UPDATE files SET status = 'pending' WHERE id = ?", (r["id"],))


def _names_below(folder: tuple[str, ...], files: set[tuple[str, ...]]) -> set[str]:
    """Dateinamen unterhalb von folder; ohne Pfad, weil auch Unterordner umbenannt sein können."""
    return {p[-1].casefold() for p in files if p[: len(folder)] == folder}


def _follow_renames(paths: dict[int, tuple[str, ...]], disk_folders: set, old_files: set, new_files: set) -> None:
    """Erkennt im Finder umbenannte Ordner und trägt den neuen Pfad in paths ein (statt löschen und neu anlegen).

    Umbenannt = fehlt auf der Platte, und am selben Platz ist ein neuer Ordner mit mindestens einer gleichen
    Datei aufgetaucht (oder beide sind ohne Dateien, z. B. ein Modul nur mit eigenen Karteikarten).
    """
    original = dict(paths)
    for folder_id in sorted(paths, key=lambda i: len(paths[i])):  # außen zuerst, dann stimmen die Pfade darin schon
        now = paths[folder_id]
        if now in disk_folders:
            continue
        inside = _names_below(original[folder_id], old_files)
        # Kein Name, den ein anderer Ordner daneben schon trägt (Groß/Klein egal): verletzte die Eindeutigkeit
        siblings = {p[-1].casefold() for i, p in paths.items() if i != folder_id and p[:-1] == now[:-1]}
        scores = {}
        for candidate in disk_folders - set(paths.values()):
            if candidate[:-1] == now[:-1] and candidate[-1].casefold() not in siblings:
                found = _names_below(candidate, new_files)
                scores[candidate] = len(inside & found) if inside or found else 1
        best = max(scores, key=scores.__getitem__, default=None)
        if best and scores[best]:
            for i, p in paths.items():
                if p[: len(now)] == now:
                    paths[i] = best + p[len(now) :]


def _moved_here(path: Path, name: str, row: sqlite3.Row) -> bool:
    """Ist die Datei an path die verschwundene Datei row? Verschieben und Umbenennen erhalten Größe und Datum."""
    stat = path.stat()
    return (
        Path(name).suffix.lower() == Path(row["name"]).suffix.lower()  # andere Endung: anders lesen, also neu
        and (stat.st_size, stat.st_mtime) == (row["size"], row["mtime"])
        and (row["sha256"] is None or file_sha256(path) == row["sha256"])
    )
