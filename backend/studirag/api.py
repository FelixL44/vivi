import json
import re
import time
from collections.abc import Iterator

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import fach, groq
from .db import connect
from .indexing import IndexingError, document_pages, transcribe_question
from .search import search as hybrid_search
from .search import _folder_in, suggest
from .storage import INBOX, MEDIA, Conflict, Store, UserError, status_for

router = APIRouter(prefix="/api")


def store(request: Request) -> Iterator[Store]:
    conn = connect(request.app.state.db_path)
    try:
        yield Store(conn, request.app.state.modules_dir)
    finally:
        conn.close()


class FolderIn(BaseModel):
    name: str
    parent_id: int | None = None  # None = neues Modul


class FolderPatch(BaseModel):
    name: str | None = None
    parent_id: int | None = None
    chat_model: str | None = None  # nur Module; null = Standardmodell
    freigabe: list[str] | None = None  # Cloud-Anbieter (providers.ANBIETER); null = wie Elternordner, [] = nur lokal
    fach: str | None = None  # nur Module; null = kein Fachpaket


class FilePatch(BaseModel):
    name: str | None = None
    folder_id: int | None = None


class SearchIn(BaseModel):
    query: str = Field(min_length=1)
    folder_id: int | None = None  # None = alle Module; sonst Modul oder Ordner samt Unterordnern
    k: int = Field(default=5, ge=1, le=50)


@router.get("/tree")
def tree(s: Store = Depends(store)):
    return s.tree()


@router.post("/folders")
def create_folder(body: FolderIn, s: Store = Depends(store)):
    if body.parent_id is None and body.name.strip().casefold() == INBOX.casefold():
        raise Conflict(f"„{INBOX}“ ist für lose Dateien reserviert. Bitte einen anderen Namen wählen.")
    return {"id": s.create_folder(body.parent_id, body.name)}


@router.patch("/folders/{folder_id}")
def update_folder(folder_id: int, body: FolderPatch, request: Request, s: Store = Depends(store)):
    if "chat_model" in body.model_fields_set:
        s.set_chat_model(folder_id, body.chat_model)
    if "freigabe" in body.model_fields_set:
        s.set_freigabe(folder_id, body.freigabe)
    if "fach" in body.model_fields_set:
        if body.fach is not None and body.fach not in fach.available():
            raise UserError("Dieses Fachpaket ist auf diesem Rechner nicht vorhanden.")
        s.set_fach(folder_id, body.fach)
        try:  # Gesetze als normale Dateien ins Modul; gleicher Inhalt schon da → bleibt die vorhandene Datei
            for law in fach.law_files(body.fach) if body.fach else []:
                with open(law, "rb") as data:
                    s.save_upload(folder_id, f"{fach.LAWS}/{law.name}", data)
        finally:
            request.app.state.indexer.wake()
    if body.name is not None or body.parent_id is not None:
        s.update_folder(folder_id, body.name, body.parent_id)
    return {"ok": True}


@router.delete("/folders/{folder_id}")
def delete_folder(folder_id: int, request: Request, s: Store = Depends(store)):
    s.delete_folder(folder_id)
    request.app.state.index.purge(s.conn)
    return {"ok": True}


@router.post("/files")
def upload(
    request: Request,
    folder_id: int | None = Form(default=None),  # None = oberster Ordner der Pfade wird neues Modul
    files: list[UploadFile] = File(),
    paths: list[str] = Form(default=[]),  # relative Pfade bei Ordner-Uploads, parallel zu files
    sort: bool = Form(default=False),  # aus dem Chat: folder_id ist das Modul, Ordner darin nach Dateiart wie beim Eingang
    s: Store = Depends(store),
):
    if paths and len(paths) != len(files):
        raise UserError("Anzahl der Pfade passt nicht zur Anzahl der Dateien.")
    if sort and (folder_id is None or paths):
        raise UserError("Einsortieren geht nur für einzelne Dateien in einem Modul.")
    try:
        ids = [s.save_upload(_folder_in(folder_id, f.filename or "", s.tree()) if sort else folder_id,
                             paths[i] if paths else f.filename or "", f.file) for i, f in enumerate(files)]
    finally:
        request.app.state.indexer.wake()  # auch bei Teilerfolg: Gespeichertes indexieren
    return {"ids": [i for i in ids if i is not None]}


SPOKEN_MAX = 25 * 1024 * 1024  # ~25 min Sprache im Browserformat; eine Frage ist viel kürzer


@router.post("/transcribe")
def transcribe(request: Request, audio: UploadFile = File()):
    """Eingesprochene Frage im Chat → Text. Läuft lokal mit Whisper, nichts verlässt den Rechner."""
    if (audio.size or 0) > SPOKEN_MAX:
        raise UserError("Die Aufnahme ist zu lang. Bitte die Frage kürzer einsprechen.")
    began, ok = time.monotonic(), False
    try:
        text = transcribe_question(audio.file)
        ok = True
        return {"text": text}
    except IndexingError as e:
        raise UserError(str(e)) from None
    finally:
        request.app.state.track("question_dictated", erfolg=ok, dauer_s=time.monotonic() - began)


@router.patch("/files/{file_id}")
def update_file(file_id: int, body: FilePatch, request: Request, s: Store = Depends(store)):
    s.update_file(file_id, body.name, body.folder_id)
    request.app.state.indexer.wake()  # falls sich der Dateityp geändert hat
    return {"ok": True}


@router.delete("/files/{file_id}")
def delete_file(file_id: int, request: Request, s: Store = Depends(store)):
    s.delete_file(file_id)
    request.app.state.index.purge(s.conn)
    return {"ok": True}


@router.post("/inbox")
def inbox(s: Store = Depends(store)):
    """Eingang für lose Dateien, beim ersten Mal angelegt."""
    return {"id": s.inbox_id(create=True)}


@router.get("/inbox/suggestions")
def inbox_suggestions(request: Request, s: Store = Depends(store)):
    """file_id → vorgeschlagener Ordner, für eingelesene Dateien im Eingang."""
    inbox = s.inbox_id()
    rows = s.conn.execute("SELECT id FROM files WHERE folder_id = ? AND status = 'done'", (inbox,)).fetchall()
    return suggest(s, request.app.state.index, [r["id"] for r in rows]) if rows else {}


class NoteIn(BaseModel):
    folder_id: int  # Modul (dann in dessen „Notizen“) oder Ordner
    title: str
    text: str | None = Field(default=None, max_length=2_000_000)


class TextIn(BaseModel):
    text: str = Field(max_length=2_000_000)
    done: bool = False  # Mitschrift geschlossen: jetzt einlesen


@router.post("/notes")
def create_note(body: NoteIn, s: Store = Depends(store)):
    file_id = s.create_note(body.folder_id, body.title, body.text)
    return {"id": file_id, "name": s.file(file_id)[0]["name"]}


@router.put("/files/{file_id}/text")
def save_text(file_id: int, body: TextIn, request: Request, s: Store = Depends(store)):
    s.save_text(file_id, body.text, body.done)
    if body.done:
        request.app.state.indexer.wake()
        request.app.state.track(
            "note_finished", zeichen=len(body.text), mit_folien=bool(re.search(r"^Folien: ", body.text, re.M)),
            folienverweise=len(re.findall(r"\(Folie \d+\)", body.text)),
        )  # fmt: skip
    return {"ok": True}


@router.post("/files/{file_id}/retry")
def retry(file_id: int, request: Request, s: Store = Depends(store)):
    row, _ = s.file(file_id)
    with s.conn:
        s.conn.execute("UPDATE files SET status = ?, error = NULL WHERE id = ?", (status_for(row["name"]), file_id))
    request.app.state.indexer.wake()
    return {"ok": True}


class TranscriptionIn(BaseModel):
    groq: bool


@router.put("/files/{file_id}/transcription")
def transcription(file_id: int, body: TranscriptionIn, request: Request, s: Store = Depends(store)):
    """Aufnahme lokal (Standard) oder auf ihren ausdrücklichen Wunsch über Groq abschreiben; nur solange sie wartet."""
    row, path = s.file(file_id)
    if path.suffix.lower() not in MEDIA:
        raise UserError("Nur Aufnahmen werden abgeschrieben.")
    if body.groq and not groq.api_key(s.conn):
        raise UserError("Bitte zuerst unter Einstellungen → Aufnahmen einen Groq-Schlüssel eintragen.")
    with s.conn:  # nur wartende oder fehlgeschlagene: was schon läuft, läuft weiter wie gewählt
        changed = s.conn.execute(
            "UPDATE files SET transcribe_with = ?, status = 'pending', error = NULL WHERE id = ? AND status IN ('pending', 'error')",
            ("groq" if body.groq else None, file_id),
        ).rowcount
    if not changed:
        raise Conflict("Die Aufnahme wird schon abgeschrieben oder ist fertig.")
    request.app.state.indexer.wake()
    return {"ok": True}


@router.get("/files/{file_id}/pages")
def pages(file_id: int, request: Request, s: Store = Depends(store)):
    """Gelesener Text je Seite/Folie, für die Ansicht von Dateien, die der Browser nicht anzeigen kann."""
    row, _ = s.file(file_id)
    cache = request.app.state.cache_dir / f"{row['sha256']}.json"
    if row["status"] != "done" or not cache.exists():
        raise Conflict("Die Datei ist noch nicht verarbeitet.")
    return document_pages(cache)


HTML_CSP = "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:"


@router.get("/files/{file_id}/raw")
def raw(file_id: int, download: bool = False, s: Store = Depends(store)):
    row, path = s.file(file_id)
    csp = HTML_CSP if path.suffix.lower() in (".html", ".htm") else "sandbox"
    return FileResponse(
        path,
        filename=row["name"],
        content_disposition_type="attachment" if download else "inline",
        media_type="audio/mp4" if path.suffix.lower() == ".m4a" else None,  # macOS rät „audio/mp4a-latm“ (kein Containertyp)
        # sandbox: eine hochgeladene HTML-Datei darf weder JavaScript ausführen noch Bilder/Schriften aus dem Netz nachladen
        headers={"Content-Security-Policy": csp, "X-Content-Type-Options": "nosniff"},
    )


@router.post("/rescan")
def rescan(request: Request, s: Store = Depends(store)):
    s.reconcile()
    request.app.state.index.purge(s.conn)
    request.app.state.indexer.wake()
    return {"ok": True}


@router.get("/status")
def status(request: Request, s: Store = Depends(store)):
    """Fortschritt der Indexierung; problem ist ein globales Hindernis wie „Ollama läuft nicht“."""
    counts = {r[0]: r[1] for r in s.conn.execute("SELECT status, COUNT(*) FROM files GROUP BY status")}
    request.app.state.track.last_active = time.time()  # die Oberfläche fragt alle 2 s: so lange ist das Fenster offen
    indexer = request.app.state.indexer
    return {"counts": counts, "problem": indexer.problem, "transcribing": indexer.transcription(), "pull": request.app.state.pull}


@router.post("/search")
def search(body: SearchIn, request: Request, s: Store = Depends(store)):
    hits = hybrid_search(s, request.app.state.index, request.app.state.embed, body.query, body.folder_id, body.k)
    request.app.state.track("search", treffer=len(hits))
    return hits


class EventIn(BaseModel):
    name: str
    props: dict = {}


@router.post("/events")
def event(body: EventIn, request: Request):
    """Nutzungsdaten aus der Oberfläche; was nicht in telemetry.EVENTS steht, wird verworfen."""
    return {"ok": request.app.state.track(body.name, **body.props)}


@router.get("/events")
def events(limit: int = 50, s: Store = Depends(store)):
    """Die letzten gespeicherten Ereignisse, damit sie selbst sehen kann, was gezählt wird."""
    rows = s.conn.execute("SELECT ts, name, props, sent FROM events ORDER BY id DESC LIMIT ?", (min(limit, 500),))
    return [{"ts": r["ts"], "name": r["name"], "props": json.loads(r["props"]), "sent": bool(r["sent"])} for r in rows]
