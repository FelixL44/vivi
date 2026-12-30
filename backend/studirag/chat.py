"""Chat über die eigenen Unterlagen: Suche → Prompt mit nummerierten Quellen → gestreamte Antwort → gespeichert.

Das Modell zitiert mit [1], [2] (kleine lokale Modelle schaffen Nummern zuverlässiger als Dateinamen);
jede Quelle bringt ihr fertiges Label „Datei, S. x“ mit, das die Oberfläche als Link anzeigt.
"""

import json
import re
import time
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from threading import Thread
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import exa, fach, jobs, memory, notebooks
from .api import store
from .db import connect
from .providers import (
    ANBIETER, CLOUD, CLOUD_MODELS, CLOUD_PROVIDERS, FOREIGN_SCRIPT, Abort, ProviderError, cloud_anbieter, get_provider, is_cloud, short,
    warm_up,
)
from .search import label, scope_file_ids, search
from .settings import label as model_label
from .settings import load
from .storage import Conflict, NotFound, Store, UserError
from .telemetry import error_code

router = APIRouter(prefix="/api")

SOURCES = 5  # Stellen je Antwort: 5 × ~500 Tokens + Verlauf passen gut in num_ctx 8192
# Cloud-Modelle haben Platz und Tempo für mehr, und die Suche verfehlt seltener etwas (Testdaten: 5 → 49/55, 15 → 53/55 Stellen)
CLOUD_SOURCES = 15
FAST_SOURCES = 3  # Schnellmodus: Wartezeit bis zum ersten Wort wächst mit der Länge der Quellen
HISTORY = 2  # nur die vorige Frage zählt (für Suche und Prompt), frühere Antworten nicht
NEW_TITLE = "Neuer Chat"
NOTHING_FOUND = "Dazu habe ich in deinen Unterlagen nichts gefunden."
WEB_NOTHING_FOUND = "Dazu habe ich im Internet nichts gefunden."
# Fach aus dem Modul („Jura“ → „Jura-Studentin“), sonst neutral. Fachmodelle werden mit genau diesem Prompt trainiert
# (training/): Wortlaut ändern heißt neu trainieren.
SYSTEM_TEMPLATE = f"""Du bist ein Lernassistent für eine {{studentin}}. Du beantwortest Fragen anhand der nummerierten Quellen \
aus ihren Unterlagen, die mit jeder Frage mitkommen, und erklärst sie so, wie es eine gute Tutorin tun würde: \
verständlich, in ganzen Sätzen und mit den Zusammenhängen.

Regeln:
- Antworte immer auf Deutsch, auch wenn die Quellen englisch sind.
- Beginne mit der Kernaussage in ein bis zwei Sätzen. Danach erklärst du genauer: bei „Was ist …?“ Definition, \
Erklärung und ein Beispiel; bei „Warum/Wie …?“ Gründe oder Ablauf; bei Vergleichen Gemeinsamkeiten, dann Unterschiede.
- Schreibe flüssig in Absätzen. Aufzählungen nur für echte Listen wie Schritte oder Merkmale.
- Jeder Satz mit Inhalt aus den Quellen endet mit der Nummer seiner Quelle in eckigen Klammern, zum Beispiel: \
„Der Effekt war klein [2].“
- Eigene Schlussfolgerungen, Verbindungen oder Einordnungen, die so nicht in den Quellen stehen, kennzeichnest du direkt \
dahinter: „(Interpretation: …)“. Erfinde dabei keine Zahlen, Studien, Namen oder Seitenzahlen.
- Prüfe genau, ob eine Quelle die Frage wirklich beantwortet. Ähnliche Begriffe oder Zahlen aus einem anderen \
Zusammenhang zählen nicht.
- Steht die Antwort nicht in den Quellen, schreibe nur diesen einen Satz: „{NOTHING_FOUND}“ Rate nicht.
- Rückfragen wie „Und wer hat das kritisiert?“ beziehen sich auf die vorige Frage; suche die Antwort in den Quellen."""


# Große Cloud-Modelle dürfen aus den Quellen schließen; kleine lokale raten dann (deshalb dort die strengen Regeln)
_STRICT = SYSTEM_TEMPLATE[SYSTEM_TEMPLATE.index("- Prüfe genau"):SYSTEM_TEMPLATE.index("- Rückfragen")]
_CLOUD_RULES = f"""- Nicht jede Quelle passt zur Frage: Nutze nur die passenden. Ähnliche Begriffe oder Zahlen aus einem anderen \
Zusammenhang zählen nicht.
- Steht die Antwort nicht wörtlich da, lässt sich aber aus einer oder mehreren Quellen erschließen, dann beantworte die \
Frage: Belege, woraus du schließt, und kennzeichne den Schluss mit „(Interpretation: …)“.
- Beantworten die Quellen nur einen Teil der Frage, beantworte diesen Teil und sage in einem Satz, was in den Quellen fehlt.
- Geben die Quellen für die Frage gar nichts her, schreibe nur diesen einen Satz: „{NOTHING_FOUND}“ Rate nicht und \
ergänze kein Wissen von außen.
"""


def system_prompt(fach_name: str | None = None) -> str:
    return SYSTEM_TEMPLATE.format(studentin=f"{fach_name}-Studentin" if fach_name else "Studentin")


SYSTEM = system_prompt()
# Auf dem Intel-Mac schreibt das Modell nur ~5 Tokens/s: jeder eingesparte Satz spart Sekunden
SHORT_RULE = "\n- Fasse dich kurz: Kernaussage und höchstens vier weitere Sätze."
# Eigene Anweisung (settings.answer_style) direkt hinter der Frage: im Systemprompt ignorierte qwen3.5:9b sie oft
# („Antworte in Stichpunkten“ 0/6), und mit „geht den Stilregeln vor“ hielt es „nichts gefunden“ schlechter ein (27.12.2026)
STYLE_HEAD = "Form der Antwort, falls die Quellen die Frage beantworten:"


def _previous(history: list[dict]) -> str | None:
    """Letzte echte Frage: „Merk dir …“ ist keine Frage und darf nicht an Cloud-Modelle oder Exa weitergehen."""
    return next((m["content"] for m in reversed(history) if m["role"] == "user" and memory.explicit(m["content"]) is None), None)


def build_messages(question: str, sources: list[dict], history: list[dict], short_answer: bool = False, notebook: dict | None = None,
                   fach_name: str | None = None, web: bool = False, memories: list[dict] | None = None,
                   placement: str = "user", cloud: bool = False, style: str = "") -> list[dict]:
    # Hersteller-CLIs lesen „@pfad“ in der Eingabe teils als Dateianhang: für Cloud-Anbieter „@“ im Quelltext entschärfen
    esc = (lambda t: t.replace("@", "@\u200b")) if cloud else (lambda t: t)
    context = "\n\n".join(f"[{s['n']}] {esc(s['label'])}\n{esc(s['text'])}" for s in sources)
    # Frühere Antworten bewusst nicht mitschicken: qwen2.5:7b schrieb sie bei neuen Fragen ab und ergänzte Wissen von
    # außen (Pilot 25.10.2026; Testdaten, je 5 Läufe: Wiederholung 3 → 0, erfundene Formel 5 → 0, Rückfragen 8/10 → 10/10)
    previous = _previous(history)
    # Die vorige Frage ausdrücklich nennen: Ohne sie erkannte qwen2.5:7b Rückfragen nicht (getestet)
    asked = f"Vorige Frage: {previous}\nFrage: {question}" if previous else f"Frage: {question}"
    project = (
        f"Projektinformation (keine Wissensquelle):\nNotebook: {notebook['name']}\nBeschreibung: {notebook['description']}\n\n"
        if notebook is not None else ""
    )
    wish = f"{STYLE_HEAD} {esc(style)}\n\n" if style else ""
    system = system_prompt(fach_name)
    if cloud:
        system = system.replace(_STRICT, _CLOUD_RULES)
    if web:  # gleiche Regeln, nur die Herkunft der Quellen stimmt dann
        system = system.replace("aus ihren Unterlagen", "aus einer Internetsuche").replace(NOTHING_FOUND, WEB_NOTHING_FOUND)
    # Erinnerungen über sie in ihrer Nachricht, nicht im Systemprompt: Fachmodelle sind auf dessen Wortlaut
    # trainiert. „system“ nur für den Vergleich in scripts/eval_memory.py.
    about = memory.block(memories) + "\n\n" if memories else ""
    in_system = "\n\n" + about.strip() if about and placement == "system" else ""
    return [
        {"role": "system", "content": project + system + (SHORT_RULE if short_answer else "") + in_system},
        # Sprache auch ganz am Ende: kleine Modelle halten sich am stärksten an das zuletzt Gelesene (Qwen → Chinesisch)
        {"role": "user", "content": f"{'' if in_system else about}Quellen:\n\n{context}\n\n{asked}\n\n{wish}Antworte auf Deutsch."},
    ]


FileId = Annotated[int, Field(strict=True, gt=0)]


class ChatIn(BaseModel):
    folder_id: int | None = None  # Suchbereich: None = alle Module, sonst ein Modul oder Ordner
    file_ids: list[FileId] | None = Field(default=None, min_length=1)
    notebook_id: FileId | None = None


class ChatPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    folder_id: int | None = None  # nur wenn mitgeschickt; null = alle Module
    file_ids: list[FileId] | None = Field(default=None, min_length=1)  # null hebt die Dateiauswahl auf


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    model: str | None = Field(default=None, min_length=1, max_length=200)


def _with_files(s: Store, rows) -> list[dict]:
    chats = []
    for row in rows:
        chat = dict(row)
        files_only = chat.pop("files_only")
        chat["file_ids"] = notebooks.source_ids(s, chat["notebook_id"]) if chat["notebook_id"] is not None else (
            [r[0] for r in s.conn.execute("SELECT file_id FROM chat_files WHERE chat_id = ? ORDER BY file_id", (chat["id"],))]
            if files_only else None
        )
        chats.append(chat)
    return chats


def _chat(s: Store, chat_id: int) -> dict:
    row = s.conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    if row is None:
        raise NotFound("Chat nicht gefunden.")
    return _with_files(s, [row])[0]


def _validate_files(s: Store, file_ids: list[int] | None, folder_id: int | None) -> None:
    if file_ids is None:
        return
    allowed = set(s.file_ids_under(folder_id)) if folder_id is not None else None
    for file_id in set(file_ids):
        file, _ = s.file(file_id)
        if allowed is not None and file_id not in allowed:
            raise UserError("Die ausgewählten Dateien müssen im gewählten Modul oder Ordner liegen.")
        if file["status"] != "done":
            raise UserError(f"„{file['name']}“ ist noch nicht durchsuchbar. Bitte zuerst einlesen lassen.")


def _set_files(s: Store, chat_id: int, file_ids: list[int] | None) -> None:
    s.conn.execute("UPDATE chats SET files_only = ? WHERE id = ?", (file_ids is not None, chat_id))
    s.conn.execute("DELETE FROM chat_files WHERE chat_id = ?", (chat_id,))
    s.conn.executemany("INSERT INTO chat_files (chat_id, file_id) VALUES (?, ?)", [(chat_id, i) for i in set(file_ids or [])])


def _scope(s: Store, folder_id: int | None) -> tuple[int | None, int | None]:
    """(Modul, engerer Ordner): Chats werden pro Modul gespeichert, der Ordner grenzt die Suche weiter ein."""
    if folder_id is None:
        return None, None
    module = s.module_of(folder_id)
    return module, (folder_id if folder_id != module else None)


@router.get("/chats")
def list_chats(s: Store = Depends(store)):
    # Für die Chatliste: zuletzt benutzt zuerst, mit Zeit der letzten Nachricht und dem Modell der letzten Antwort
    return _with_files(s, s.conn.execute("""
        SELECT c.*, COALESCE(MAX(m.created_at), c.created_at) AS last_at,
               (SELECT model FROM messages WHERE chat_id = c.id AND role = 'assistant' AND model IS NOT NULL
                ORDER BY id DESC LIMIT 1) AS last_model
        FROM chats c LEFT JOIN messages m ON m.chat_id = c.id
        GROUP BY c.id ORDER BY last_at DESC, c.id DESC""").fetchall())


@router.post("/chats")
def create_chat(body: ChatIn, s: Store = Depends(store)):
    if body.notebook_id is not None:
        book = notebooks.notebook(s, body.notebook_id, writable=True)
        if body.folder_id not in (None, book["module_id"]) or body.file_ids is not None:
            raise UserError("Der Suchbereich eines Notebook-Chats wird durch seine Notebook-Quellen bestimmt.")
        module_id, folder_id = book["module_id"], None
    else:
        module_id, folder_id = _scope(s, body.folder_id)
        _validate_files(s, body.file_ids, body.folder_id)
    with s.conn:
        chat_id = s.conn.execute(
            "INSERT INTO chats (module_id, folder_id, title, notebook_id) VALUES (?, ?, ?, ?)",
            (module_id, folder_id, NEW_TITLE, body.notebook_id),
        ).lastrowid
        if body.file_ids is not None:
            _set_files(s, chat_id, body.file_ids)
    return _chat(s, chat_id)


@router.get("/chats/{chat_id}")
def get_chat(chat_id: int, s: Store = Depends(store)):
    rows = s.conn.execute("SELECT id, role, content, sources, model, memories, aborted, created_at FROM messages WHERE chat_id = ? ORDER BY id",
                          (chat_id,))
    messages = [{**dict(r), "sources": json.loads(r["sources"]) if r["sources"] else None,
                 "memories": json.loads(r["memories"]) if r["memories"] else None} for r in rows]
    return {**_chat(s, chat_id), "messages": messages}


@router.patch("/chats/{chat_id}")
def update_chat(chat_id: int, body: ChatPatch, s: Store = Depends(store)):
    chat = _chat(s, chat_id)
    if chat["notebook_id"] is not None and ({"folder_id", "file_ids"} & body.model_fields_set):
        raise UserError("Bitte die Quellen direkt im Notebook auswählen. Sein Chat bleibt auf dieses Notebook begrenzt.")
    if "folder_id" in body.model_fields_set or "file_ids" in body.model_fields_set:
        scope = body.folder_id if "folder_id" in body.model_fields_set else chat["folder_id"] or chat["module_id"]
        _validate_files(s, body.file_ids if "file_ids" in body.model_fields_set else chat["file_ids"], scope)
    with s.conn:
        if body.title is not None:
            s.conn.execute("UPDATE chats SET title = ? WHERE id = ?", (body.title, chat_id))
        if "folder_id" in body.model_fields_set:
            s.conn.execute("UPDATE chats SET module_id = ?, folder_id = ? WHERE id = ?", (*_scope(s, body.folder_id), chat_id))
        if "file_ids" in body.model_fields_set:
            _set_files(s, chat_id, body.file_ids)
        updated = _chat(s, chat_id)
        if updated["model"] and (anbieter := cloud_anbieter(updated["model"])) and _chat_coverage(s, updated, anbieter) is None:
            s.conn.execute("UPDATE chats SET model = NULL WHERE id = ?", (chat_id,))
            updated = _chat(s, chat_id)
    return updated


@router.delete("/chats/{chat_id}")
def delete_chat(chat_id: int, s: Store = Depends(store)):
    _chat(s, chat_id)
    with s.conn:
        s.conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
    return {"ok": True}


def _coverage(
    s: Store, anbieter: str, *, folder_id: int | None = None, notebook_id: int | None = None, file_ids: list[int] | None = None,
) -> dict | None:
    """Abdeckung eines Cloud-Anbieters im Bereich; None = keine einzige Datei freigegeben (Modell dort nicht erlaubt)."""
    shared_all = set(s.shared_file_ids(anbieter))
    if notebook_id is not None:
        book = notebooks.notebook(s, notebook_id)
        in_module = set(s.file_ids_under(book["module_id"]))
        scope_files = {
            r[0] for r in s.conn.execute(
                "SELECT file_id FROM notebook_files WHERE notebook_id = ? AND included = 1", (notebook_id,),
            ) if r[0] in in_module
        }
    elif file_ids is not None:
        allowed = set(s.file_ids_under(folder_id)) if folder_id is not None else {
            r[0] for r in s.conn.execute("SELECT id FROM files")
        }
        scope_files = set(file_ids) & allowed
    elif folder_id is not None:
        scope_files = set(s.file_ids_under(folder_id))
    else:
        scope_files = {r[0] for r in s.conn.execute("SELECT id FROM files")}

    shared_files = scope_files & shared_all
    if not shared_files:
        return None

    if notebook_id is not None or file_ids is not None:
        shared, total, unit = len(shared_files), len(scope_files), "Dateien"
        partial = shared < total
    elif folder_id is None:
        inbox = s.inbox_id()
        modules = [
            r for r in s.conn.execute("SELECT id, freigabe FROM folders WHERE parent_id IS NULL ORDER BY id")
            if r["id"] != inbox
        ]
        shared_modules = sum(
            1 for m in modules
            if (files := set(s.file_ids_under(m["id"]))) and (files & shared_all)
            or (not files and anbieter in json.loads(m["freigabe"] or "[]"))
        )
        if 0 < shared_modules < len(modules):
            shared, total, unit, partial = shared_modules, len(modules), "Modulen", True
        elif len(shared_files) < len(scope_files):
            shared, total, unit, partial = len(shared_files), len(scope_files), "Dateien", True
        else:
            shared, total, unit, partial = len(modules), len(modules), "Modulen", False
    else:
        children = [
            ids for r in s.conn.execute("SELECT id FROM folders WHERE parent_id = ? ORDER BY id", (folder_id,))
            if (ids := set(s.file_ids_under(r["id"])))
        ]
        has_direct = bool(s.conn.execute("SELECT 1 FROM files WHERE folder_id = ? LIMIT 1", (folder_id,)).fetchone())
        shared_children = sum(1 for ids in children if ids & shared_all)
        if len(shared_files) == len(scope_files):
            partial = False
            shared, total, unit = (len(children), len(children), "Ordnern") if children and not has_direct else (
                len(scope_files), len(scope_files), "Dateien"
            )
        elif not has_direct and 0 < shared_children < len(children):
            shared, total, unit, partial = shared_children, len(children), "Ordnern", True
        else:
            shared, total, unit, partial = len(shared_files), len(scope_files), "Dateien", True

    short_name = ANBIETER[anbieter].split(" (")[0]
    hint = f"{short_name} durchsucht {shared} von {total} {unit}" if partial else None
    return {"shared": shared, "total": total, "unit": unit, "partial": partial, "hint": hint}


def _unread(s: Store, indexer, chat: dict, anbieter: str | None) -> str:
    """Satz über Dateien im Suchbereich, die (noch) nicht durchsuchbar sind, sonst "". Auf Intel-Macs dauert das Einlesen
    Stunden; „nichts gefunden“ allein klang dann, als stünde es nicht in den Unterlagen (Nutzerin, 30.12.2026).
    Wartende Dateien des Bereichs kommen dafür als Nächstes dran."""
    ids = scope_file_ids(s, chat["folder_id"] or chat["module_id"], chat["file_ids"], anbieter)
    scope = "" if ids is None else f"WHERE id IN ({','.join(str(int(i)) for i in ids)})"
    counts = dict(s.conn.execute(f"SELECT status, COUNT(*) FROM files {scope} GROUP BY status").fetchall())
    waiting = counts.get("pending", 0) + counts.get("processing", 0)
    files = lambda n: f"{n} {'Datei' if n == 1 else 'Dateien'}"  # noqa: E731
    notes = []
    if waiting:
        indexer.first = ids or []
        notes.append(f"In diesem Bereich sind {files(waiting)} noch nicht eingelesen, die Antwort kann dort stehen. " + (
            f"Das Einlesen pausiert gerade: {indexer.problem}" if indexer.problem else
            "Ich lese sie als Nächstes ein: Lass Vivi offen und frag mich danach noch einmal."))
    if failed := counts.get("error", 0):
        notes.append(f"{files(failed)} konnte ich nicht lesen (unter „Dateien“ mit „Fehler“ markiert).")
    if unsupported := counts.get("unsupported", 0):
        notes.append(f"{files(unsupported)} kann ich in diesem Format nicht durchsuchen.")
    return " ".join(notes)


def _chat_coverage(s: Store, chat: dict, anbieter: str) -> dict | None:
    if chat["notebook_id"] is not None:
        return _coverage(s, anbieter, notebook_id=chat["notebook_id"])
    return _coverage(s, anbieter, folder_id=chat["folder_id"] or chat["module_id"], file_ids=chat["file_ids"])


def _validate_model(s: Store, chat: dict, model: str) -> str | None:
    """Prüft, ob model in diesem Chat erlaubt ist (Vertrauensgrenze); gibt den Cloud-Anbieter oder None (lokal) zurück."""
    if is_cloud(model, {}):
        raise Conflict(CLOUD)
    if anbieter := cloud_anbieter(model):
        if anbieter not in CLOUD_PROVIDERS:
            raise Conflict(f"{ANBIETER.get(anbieter, anbieter)} ist auf diesem Rechner nicht verfügbar.")
        if _chat_coverage(s, chat, anbieter) is None:
            raise Conflict(
                f"Für {ANBIETER[anbieter]} sind in diesem Bereich keine Dateien freigegeben. "
                "Bitte unter Einstellungen → Freigaben freigeben oder ein lokales Modell wählen."
            )
        return anbieter
    if model.split("/", 1)[0] in ("claude", *ANBIETER):
        raise Conflict(f"Das Cloud-Modell „{model}“ ist nicht verfügbar.")
    return None


@router.get("/chat/models")
def chat_models(
    folder_id: int | None = None,
    notebook_id: int | None = None,
    file_ids: Annotated[list[FileId] | None, Query()] = None,
    files_only: bool = False,
    chat_id: int | None = None,
    s: Store = Depends(store),
):
    """Modelle für den aktuellen Chat-Bereich. Cloud-Modelle immer: connected = CLI angemeldet,
    allowed = verbunden und im Bereich etwas freigegeben. Gesperrt wird beim Senden (_validate_model), nicht hier."""
    if chat_id is not None:
        chat = _chat(s, chat_id)
        module_id = chat["module_id"]
        coverage_of = lambda anbieter: _chat_coverage(s, chat, anbieter)  # noqa: E731
    elif notebook_id is not None:
        book = notebooks.notebook(s, notebook_id)
        module_id = book["module_id"]
        coverage_of = lambda anbieter: _coverage(s, anbieter, notebook_id=notebook_id)  # noqa: E731
    else:
        module_id = s.module_of(folder_id) if folder_id is not None else None
        selected = (file_ids or []) if files_only or file_ids is not None else None
        coverage_of = lambda anbieter: _coverage(s, anbieter, folder_id=folder_id, file_ids=selected)  # noqa: E731

    settings = load(s.conn)
    default = short(_chat_model(s, settings, module_id))
    try:
        local = [short(m) for m in getattr(get_provider(settings), "list_models", lambda: [])()]
    except ProviderError:
        local = []
    if default and not cloud_anbieter(default) and not is_cloud(default, {}) and default not in local:
        local = [default, *local]

    out = [
        {"model": m, "label": model_label(m), "anbieter": None, "anbieter_label": None, "default": m == default, "coverage": None,
         "connected": True, "allowed": True}
        for m in local
    ]
    for anbieter, anbieter_label in ANBIETER.items():
        if anbieter not in CLOUD_PROVIDERS:
            continue
        connected = bool(CLOUD_PROVIDERS[anbieter](settings).list_models())
        coverage = coverage_of(anbieter)
        for m in (m for m, (a, _) in CLOUD_MODELS.items() if a == anbieter):
            out.append({
                "model": m, "label": model_label(m), "anbieter": anbieter, "anbieter_label": anbieter_label,
                "default": m == default, "coverage": coverage, "connected": connected, "allowed": connected and coverage is not None,
            })
    return out


@router.post("/chats/{chat_id}/messages")
def ask(chat_id: int, body: MessageIn, request: Request, s: Store = Depends(store)):
    """Antwort als NDJSON-Stream: {type: sources}, {type: token}…, dann {type: done}, {type: error} oder {type: stopped}."""
    chat = _chat(s, chat_id)
    book = notebooks.notebook(s, chat["notebook_id"], writable=True) if chat["notebook_id"] is not None else None
    settings = load(s.conn)
    if (fakt := memory.explicit(body.content)) is not None:  # „Merk dir …“: sofort speichern, ohne Modell
        return StreamingResponse(_remember(request.app, s, chat, body.content, fakt, settings), media_type="application/x-ndjson")
    chosen = short(body.model) if body.model is not None else chat["model"]
    model = chosen or _chat_model(s, settings, chat["module_id"])
    if not model:
        raise UserError("Bitte zuerst in den Einstellungen ein Chat-Modell auswählen.")
    anbieter = _validate_model(s, chat, model)
    if body.model is not None and chat["model"] != model:
        with s.conn:
            s.conn.execute("UPDATE chats SET model = ? WHERE id = ?", (model, chat_id))
    abort = request.app.state.answers[chat_id] = Abort()  # schon vor der Suche: auch die dauert auf dem Intel-Mac

    history = [
        dict(r)
        for r in s.conn.execute(
            "SELECT role, content FROM messages WHERE chat_id = ? ORDER BY id DESC LIMIT ?", (chat_id, HISTORY)
        )
    ][::-1]
    if _previous(history) == body.content:  # „Noch einmal fragen“: keine Rückfrage zu sich selbst
        history = []
    previous = _previous(history)
    fast = settings["fast_mode"] and anbieter is None
    count = FAST_SOURCES if fast else SOURCES
    short_answer = settings["short_answers"] or fast
    module = s.folder(chat["module_id"]) if chat["module_id"] else None
    web = settings["web_search"]
    if web:  # Internetsuche (Schalter im Chat): nur die Frage geht an Exa, keine lokalen Unterlagen
        query = f"{previous}\n{body.content}" if previous else body.content
        sources = [{"n": n, **h} for n, h in enumerate(exa.search(settings["exa_api_key"], query, count), 1)]
    else:
        # shortcut: Rückfragen („Und bei Milgram?“) sucht search() auch zusammen mit der vorigen Frage; ein eigener
        # Umformulierungs-Aufruf ans Modell wäre genauer, kostet auf dem Intel-Mac aber viele Sekunden
        hits = search(
            s, request.app.state.index, request.app.state.embed, body.content, chat["folder_id"] or chat["module_id"],
            CLOUD_SOURCES if anbieter else count, file_ids=chat["file_ids"], fach=module and module["fach"],
            embed_model=settings["embed_model"], anbieter=anbieter, previous=previous,
        )
        sources = [
            {
                "n": n,
                **{k: h[k] for k in ("file_id", "file", "module", "folder", "page")},
                "label": label(h["file"], h["page"], h["heading"]),
                "text": h["text"],
            }
            for n, h in enumerate(hits, 1)
        ]
    unread = "" if web else _unread(s, request.app.state.indexer, chat, anbieter)
    answer_model = None
    used: list[dict] = []
    if sources:
        used = memory.for_prompt(s.conn, settings, chat["module_id"], anbieter, request.app.state.embed, body.content, fast)
        fach_name = fach.FAECHER.get(module["fach"] or "", {}).get("name") if module else None
        # Name/Beschreibung des Notebooks gehören zu keinem freigegebenen Ordner: an Cloud-Anbieter gehen sie nicht mit
        messages = build_messages(body.content, sources, history, short_answer=short_answer, notebook=book if anbieter is None else None,
                                  fach_name=fach_name, web=web, memories=used, placement=settings["memory_placement"],
                                  cloud=anbieter is not None, style=settings["answer_style"])
        provider = CLOUD_PROVIDERS[anbieter](settings) if anbieter else get_provider(settings)
        provider.abort = abort
        start = partial(provider.chat_stream, model, messages)
        answer_model = model
    elif web:
        start = partial(iter, [f"{WEB_NOTHING_FOUND} Versuch es mit anderen Stichworten."])
    elif unread:
        start = partial(iter, [f"Dazu kann ich noch nichts sagen. {unread}"])
    else:
        reason = (
            "In diesem Bereich sind noch keine freigegebenen Dateien durchsuchbar. Bitte einlesen lassen oder ein lokales Modell wählen."
            if anbieter is not None else
            "In diesem Notebook sind noch keine eingeschlossenen Quellen durchsuchbar. Bitte Quellen hinzufügen oder einlesen lassen."
            if book is not None else
            "Die ausgewählten Dateien sind in diesem Bereich nicht mehr durchsuchbar. Bitte starte einen neuen Chat mit einer anderen Auswahl."
            if chat["file_ids"] is not None else "In diesem Bereich gibt es noch keine durchsuchbaren Dateien."
        )
        start = partial(iter, [f"{NOTHING_FOUND} {reason}"])
    question = (chat_id, body.content, chat["title"] == NEW_TITLE)
    track = partial(request.app.state.track, modell=model, anbieter=anbieter or "lokal", schnellmodus=fast, kurz=short_answer, internet=web,
                    anweisung=bool(settings["answer_style"]), notebook=book is not None, fach=bool(module and module["fach"]))
    return StreamingResponse(
        _stream(request.app.state.db_path, question, sources, start, track, model=answer_model, memories=used, unread=unread,
                after=partial(memory.schedule, request.app, chat_id), abort=abort),
        media_type="application/x-ndjson",
    )


@router.post("/chats/{chat_id}/stop")
def stop(chat_id: int, request: Request):
    """„Stopp“: beendet die laufende Antwort samt Anfrage ans Modell. ok = False: gerade läuft (noch) keine."""
    abort = request.app.state.answers.get(chat_id)
    running = abort is not None and not abort.finished
    if running:
        abort.stop()
    return {"ok": running}


REMEMBERED = "Okay, das merke ich mir: „{fakt}“. Du findest es unter Einstellungen → Erinnerungen."
MEMORY_OFF = "Erinnerungen sind gerade ausgeschaltet. Du kannst sie unter Einstellungen → Erinnerungen einschalten."


def _remember(app, s: Store, chat: dict, content: str, fakt: str, settings: dict) -> Iterator[str]:
    """„Merk dir …“: Erinnerung sofort anlegen (ohne Modell) und wie eine Antwort im Chat zeigen.
    Alles wird hier schon gespeichert: die Verbindung der Anfrage ist beim Streamen geschlossen."""
    memory_id = None
    if settings["memory"]:
        fakt = fakt[0].upper() + fakt[1:]
        memory_id = memory.add(s.conn, fakt, quelle="manuell", chat_id=chat["id"])
        app.state.track("memory_added", quelle="manuell")
        reply = REMEMBERED.format(fakt=fakt.rstrip(". "))
    else:
        reply = MEMORY_OFF
    with s.conn:
        s.conn.execute("INSERT INTO messages (chat_id, role, content, memory_checked) VALUES (?, 'user', ?, 1)", (chat["id"], content))
        message_id = s.conn.execute("INSERT INTO messages (chat_id, role, content) VALUES (?, 'assistant', ?)", (chat["id"], reply)).lastrowid
        if chat["title"] == NEW_TITLE:
            s.conn.execute("UPDATE chats SET title = ? WHERE id = ?", (content[:80], chat["id"]))
    lines = [_line(type="sources", sources=[], model=None)]
    if memory_id is not None:
        lines.append(_line(type="memory_saved", id=memory_id, text=fakt))
    return iter([*lines, _line(type="token", text=reply), _line(type="done", message_id=message_id, model=None)])


def _chat_model(s: Store, settings: dict, module_id: int | None) -> str:
    """Eigenes Modell des Moduls, sonst das Fachmodell (falls installiert), sonst das Standard-Chatmodell."""
    module = s.folder(module_id) if module_id else None
    if module is None:
        return settings["chat_model"]
    return module["chat_model"] or fach.model(module["fach"], settings) or settings["chat_model"]


class WarmupIn(BaseModel):
    folder_id: int | None = None  # Modul oder Ordner darin: das Modul kann ein eigenes Chat-Modell haben
    learn: bool = False  # Lernmodell (Karten, Glossar, Abfrage) statt Chat-Modell
    model: str | None = None  # konkret gewähltes Modell im Chat; Cloud-Modelle werden nicht vorgeladen


@router.post("/warmup")
def warmup(body: WarmupIn, s: Store = Depends(store)):
    """Lädt lokale Modelle schon beim Öffnen von Chat oder Lernen; antwortet sofort, geladen wird im Hintergrund."""
    settings = load(s.conn)
    if body.learn:
        model = jobs.learning_model(settings)
    elif body.model is not None:
        model = body.model
    else:
        model = _chat_model(s, settings, s.module_of(body.folder_id) if body.folder_id is not None else None)
    if cloud_anbieter(model) or is_cloud(model or "", {}):
        return {"ok": True}
    Thread(target=warm_up, args=(settings, model), daemon=True).start()
    return {"ok": True}


def _line(**event) -> str:
    return json.dumps(event, ensure_ascii=False) + "\n"


def _execute(db_path: Path, sql: str, args: tuple) -> int | None:
    conn = connect(db_path)  # eigene Verbindung: die der Anfrage ist beim Streamen schon zu
    try:
        with conn:
            return conn.execute(sql, args).lastrowid
    finally:
        conn.close()


def _stream(
    db_path: Path,
    question: tuple[int, str, bool],
    sources: list[dict],
    start: Callable[[], Iterator[str]],
    track: Callable[..., object] = lambda *a, **k: None,
    *,
    model: str | None = None,
    memories: list[dict] | None = None,
    unread: str = "",  # Hinweis auf nicht eingelesene Dateien, nur hinter „nichts gefunden“
    after: Callable[[], object] = lambda: None,
    abort: Abort,
) -> Iterator[str]:
    """Erst die gefundenen Stellen (sofort), dann die Antwort.

    Ollama schickt bis zum ersten Wort nichts, auf dem Intel-Mac 1–3 Minuten; so kann sie schon die Stellen lesen.
    Die Frage wird erst gespeichert, wenn das Modell antwortet: Ist Ollama aus oder stoppt sie vorher, bleibt der Chat unverändert.
    """
    chat_id, content, retitle = question
    answer: list[str] = []
    tokens = None
    saved = asked = False
    began, first = time.monotonic(), None
    outcome = {"neustart": False, "fehler": False, "abgebrochen": True}  # abgebrochen, bis done oder error kommt

    def save(aborted: str | None = None) -> int | None:
        nonlocal saved
        if saved or not (answer or asked):
            return None
        saved = True
        return _execute(
            db_path,
            "INSERT INTO messages (chat_id, role, content, sources, model, memories, aborted) VALUES (?, 'assistant', ?, ?, ?, ?, ?)",
            (chat_id, "".join(answer), json.dumps(sources, ensure_ascii=False), model,
             json.dumps(memories, ensure_ascii=False) if memories else None, aborted),
        )

    try:
        yield _line(type="sources", sources=sources, model=model)
        if memories:
            yield _line(type="memories", items=memories)
        for attempt in (1, 2):
            if abort.stopped:
                raise ProviderError("gestoppt")
            tokens = start()  # Verbindungs- und Modellfehler fallen hier auf, noch vor dem ersten Wort
            for text in _stop_after_nothing_found(tokens) if sources else tokens:
                if abort.stopped:
                    raise ProviderError("gestoppt")
                if attempt == 1 and FOREIGN_SCRIPT.search(text):
                    break  # ins Chinesische gerutscht: einmal von vorn, statt Unlesbares stehen zu lassen
                if not asked:
                    asked = True
                    _execute(db_path, "INSERT INTO messages (chat_id, role, content) VALUES (?, 'user', ?)", (chat_id, content))
                    if retitle:
                        _execute(db_path, "UPDATE chats SET title = ? WHERE id = ?", (content[:80], chat_id))
                if first is None:
                    first = time.monotonic()
                answer.append(text)
                yield _line(type="token", text=text)
            else:
                break
            _close(tokens)
            answer.clear()
            outcome["neustart"] = True
            yield _line(type="restart")
        if unread and "".join(answer).startswith(NOTHING_FOUND):
            answer.append(f" {unread}")
            yield _line(type="token", text=answer[-1])
        outcome["abgebrochen"] = False
        yield _line(type="done", message_id=save(), model=model)
    except ProviderError as e:
        if abort.stopped:
            yield _line(type="stopped", message_id=save(""))  # null: noch kein Wort da, nichts gespeichert
        else:
            outcome.update(fehler=True, abgebrochen=False)
            track("error", code=error_code(e), ort="chat")
            save(str(e))
            yield _line(type="error", detail=str(e))
    finally:
        save("")  # Browser hat die Verbindung getrennt: Bisheriges trotzdem behalten
        abort.finished = True
        _close(tokens)  # beendet auch die Anfrage an das Modell
        text = "".join(answer)
        track(
            "chat_answer", **outcome, quellen=len(sources), belege=len(set(re.findall(r"\[(\d+)\]", text))),
            nichts_gefunden=text.startswith((NOTHING_FOUND, WEB_NOTHING_FOUND)), gesamt_ms=round((time.monotonic() - began) * 1000),
            erstes_wort_ms=round((first - began) * 1000) if first else None, erinnerungen=len(memories or []),
        )  # fmt: skip
        if asked:
            after()  # Erinnerungen: ihre neue Nachricht später im Hintergrund prüfen


def _stop_after_nothing_found(tokens: Iterator[str]) -> Iterator[str]:
    """Beginnt die Antwort mit „nichts gefunden“, ist danach Schluss. Mit dem ausführlicheren Antwortstil redete
    qwen2.5:7b dort weiter, mit Wissen von außen (§ 823 BGB frei erfunden als Mietrecht); der Prompt allein hielt es nicht auf."""
    text = ""
    for token in tokens:
        before, text = text, text + token
        if done := next((nf for nf in (NOTHING_FOUND, WEB_NOTHING_FOUND) if text.startswith(nf)), None):
            if len(before) < len(done):
                yield done[len(before):]
            return
        yield token


def _close(tokens) -> None:
    if close := getattr(tokens, "close", None):
        close()
