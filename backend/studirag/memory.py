"""Erinnerungen über die Nutzerin: Vivi merkt sich Fakten über sie und gibt sie jedem Chat-Modell mit.

Die Erinnerungen liegen in Vivi (SQLite), nicht im Modell: lokal, Fachmodelle und Cloud-CLIs bekommen dieselben.
Schreiben auf zwei Wegen: ausdrücklich („Merk dir …“, Knopf „Merken“, Einstellungen) sofort und ohne Modell, oder
automatisch im Hintergrund durch das lokale Lernmodell. Das sieht dabei nur ihre eigenen Nachrichten, nie Quellen oder
Antworten: Inhalte aus Unterlagen sollen nicht als „Fakt über dich“ landen. Es gibt Operationen zurück
(ADD/UPDATE/DELETE, Mem0-Prinzip), damit sich Widersprüche nicht stapeln („Prüfung verschoben“).
Gelesen wird vor jeder Antwort: alle passenden, ab ALL_UNTIL die angepinnten + die ähnlichsten zur Frage.
In den Prompt kommen sie als Block in ihrer Nachricht, nicht in den Systemprompt (Fachmodelle sind auf dessen Wortlaut
trainiert). Gemessen in scripts/eval_memory.py.
"""

import json
import logging
import platform
import re
import sqlite3
import sys
import threading
from collections.abc import Callable
from datetime import date

import numpy as np
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .api import store
from .db import connect
from .providers import FOREIGN_SCRIPT, ProviderError, get_provider
from .settings import load
from .storage import NotFound, Store, UserError
from .undo import delete as delete_row

log = logging.getLogger("studirag.memory")
router = APIRouter(prefix="/api")

KATEGORIEN = ("profil", "studium", "lernstil", "termin", "schwierigkeit")
MAX_TEXT = 300
ALL_UNTIL = 25  # bis hierhin alle passenden Erinnerungen in den Prompt, darüber nur die ähnlichsten
TOP_K = 8
FAST_K = 3  # Schnellmodus: jedes Wort im Prompt kostet auf dem Intel-Mac Wartezeit
BUDGET_CHARS = 1200  # ≈ 300 Tokens; num_ctx 8192 ist mit 5 Quellen schon knapp

# „Merk dir …“ am Anfang ihrer Nachricht: sofort speichern, ohne Modell
EXPLICIT = re.compile(r"^\s*(?:bitte\s+)?merke?\s+dir(?:\s+bitte)?\s*[:,]?\s*(?P<fakt>.+)$", re.I | re.S)
# Nur Nachrichten mit Bezug auf sie selbst prüft das Modell überhaupt (spart auf dem Intel-Mac Minuten):
# „Was ist Konformität?“ enthält keinen Fakt über sie.
SELF = re.compile(r"\b(ich|mich|mir|mein\w*|wir|uns|unser\w*|i'?m|my|me)\b", re.I)
# Termine ändern sich oft ohne „ich“: „Die Klausur wurde auf den 21.3. verschoben.“ (Eval Teil A, Vorfilter verpasste das)
TOPIC = re.compile(r"\b(klausur|prüfung|abgabe|frist|deadline|verschoben|abgesagt|semester)\w*", re.I)

BLOCK_HEAD = "Über die Studentin (keine Wissensquelle, nicht zitieren, nur nutzen, wenn es zur Frage passt):"

# Wortlaut versioniert: die Eval (Teil A) hängt daran. Version 1 begann mit „Du pflegst Vivis Erinnerungen über eine
# Studentin“: qwen3.5:9b hielt die Studentin dann für Vivi (49 % der Fakten „Vivi studiert …“, Eval 19.12.2026).
EXTRACT_VERSION = "2"
EXTRACT_TEMPERATURE = 0.1  # Fakten pflegen, nicht formulieren: möglichst gleichbleibend
EXTRACT_SYSTEM = """Du bist Vivi, eine Lernbegleiterin, und pflegst deine Erinnerungen über die Studentin, mit der du \
sprichst. Du bekommst ihre neuen Nachrichten an dich und die schon gespeicherten Erinnerungen mit Nummer.

Merke dir nur dauerhafte Fakten über SIE selbst, die beim Lernen helfen:
- profil: wie sie angesprochen werden möchte, Sprache, Lebensumstände, die fürs Lernen zählen
- studium: Fach, Semester, Uni, belegte Module
- lernstil: wie sie Dinge erklärt bekommen oder lernen möchte
- termin: Prüfungen, Abgaben, Fristen mit Datum
- schwierigkeit: Themen, die ihr nach eigener Aussage schwerfallen

Merke dir NICHT:
- Lernstoff aus Vorlesungen, Büchern oder Unterlagen („Piaget sagt …“, „Konformität ist …“). Das ist kein Fakt über sie.
- Dass sie etwas fragt. Eine Frage zu einem Thema heißt nicht, dass es ihr schwerfällt.
- Vorübergehendes (heute müde, gerade gestresst, hat Hunger).
- Fakten über andere Menschen (Freundinnen, Mitbewohner, Dozierende).

Operationen:
- ADD: neuer Fakt über sie. text = kurzer Satz in der dritten Person ohne Namen und ohne Subjekt, z. B. \
„Schreibt am 3. Februar die Klausur in Statistik.“ oder „Möchte Fachbegriffe auch auf Englisch.“ Nie über Vivi.
- UPDATE: ein gespeicherter Fakt hat sich geändert (z. B. Prüfung verschoben). id = seine Nummer, text = neue Fassung.
- DELETE: sie nimmt einen gespeicherten Fakt zurück oder er gilt nicht mehr. id = seine Nummer.
Wenn nichts davon zutrifft: leere Liste. Gib nur Operationen zurück, die sich sicher aus ihren Nachrichten ergeben."""

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "operationen": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": ["ADD", "UPDATE", "DELETE"]},
                    "id": {"type": "integer"},
                    "text": {"type": "string"},
                    "kategorie": {"type": "string", "enum": list(KATEGORIEN)},
                },
                "required": ["op"],
            },
        }
    },
    "required": ["operationen"],
}


# --- Reine Funktionen (auch für die Eval) ----------------------------------------


def explicit(text: str) -> str | None:
    """„Merk dir, dass ich Beispiele mag.“ → „dass ich Beispiele mag.“ (bleibt ein ganzer Satz); sonst None."""
    m = EXPLICIT.match(text)
    return m["fakt"].strip()[:MAX_TEXT] if m and m["fakt"].strip() else None


def guess_kategorie(text: str) -> str:
    """Kategorie für ausdrücklich Gemerktes, ohne Modell (nur fürs Ordnen in den Einstellungen)."""
    t = text.lower()
    if re.search(r"\b(prüfung|klausur|abgabe|frist|deadline|termin)\w*", t) or re.search(r"\d{1,2}\.\s?\d{1,2}\.|\b(januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember)\b", t):
        return "termin"
    if re.search(r"schwer|verstehe? .*nicht|probleme? mit|kapier", t):
        return "schwierigkeit"
    if re.search(r"erklär|beispiel|lerne|lernen|karteikarten|kurz|ausführlich|stichpunkt|fachbegriff", t):
        return "lernstil"
    if re.search(r"semester|studier|studium|uni\b|universität|bachelor|master|modul|fach", t):
        return "studium"
    return "profil"


def needs_check(text: str) -> bool:
    """Lohnt sich die Extraktion für diese Nachricht? Nur mit Bezug auf sie selbst (ich/mir/mein …) oder auf Termine."""
    return bool(SELF.search(text) or TOPIC.search(text))


def extract_messages(user_messages: list[str], facts: list[dict], today: date | None = None) -> list[dict]:
    known = "\n".join(f"[{f['id']}] {f['text']}" for f in facts) or "(noch keine)"
    new = "\n".join(f"- {m}" for m in user_messages)
    return [
        {"role": "system", "content": EXTRACT_SYSTEM},
        {"role": "user", "content": f"Heute ist der {(today or date.today()).strftime('%d.%m.%Y')}.\n\n"
                                    f"Gespeicherte Erinnerungen:\n{known}\n\nIhre neuen Nachrichten:\n{new}"},
    ]


def validate(ops: object, facts: list[dict]) -> list[dict]:
    """Nur gültige Operationen; ungültige werden verworfen statt geraten (falsche Nummer, leerer Text, fremde Schrift)."""
    known = {f["id"]: f for f in facts}
    seen = {f["text"].casefold().strip(" .") for f in facts}
    out = []
    for op in ops if isinstance(ops, list) else []:
        if not isinstance(op, dict):
            continue
        kind, text = op.get("op"), op.get("text")
        text = text.strip()[:MAX_TEXT] if isinstance(text, str) else ""
        kat = op.get("kategorie") if op.get("kategorie") in KATEGORIEN else guess_kategorie(text)
        if text and FOREIGN_SCRIPT.search(text):
            continue
        if kind == "ADD" and text and text.casefold().strip(" .") not in seen:
            seen.add(text.casefold().strip(" ."))
            out.append({"op": "ADD", "text": text, "kategorie": kat})
        elif kind == "UPDATE" and op.get("id") in known and text and text.casefold().strip(" .") not in seen:
            seen.add(text.casefold().strip(" ."))
            out.append({"op": "UPDATE", "id": op["id"], "text": text, "kategorie": kat})
        elif kind == "DELETE" and op.get("id") in known:
            out.append({"op": "DELETE", "id": op["id"]})
    return out


def extract(complete_json: Callable[[list[dict], dict], dict], user_messages: list[str], facts: list[dict],
            today: date | None = None) -> list[dict]:
    """Fragt das Modell nach Operationen; complete_json(messages, schema) → dict."""
    reply = complete_json(extract_messages(user_messages, facts, today), EXTRACT_SCHEMA)
    return validate(reply.get("operationen") if isinstance(reply, dict) else None, facts)


def block(facts: list[dict]) -> str:
    return BLOCK_HEAD + "\n" + "\n".join(f"- {f['text']}" for f in facts)


def pick(facts: list[dict], query_vector: Callable[[], np.ndarray | None], vectors: Callable[[list[dict]], np.ndarray | None],
         fast: bool = False) -> list[dict]:
    """Welche Erinnerungen in den Prompt kommen: bis ALL_UNTIL alle, sonst angepinnte, Lernstil + die ähnlichsten zur Frage.
    Dann gekürzt auf FAST_K (Schnellmodus) bzw. BUDGET_CHARS; angepinnte und Lernstil zuerst."""
    # Lernstil gilt für jede Antwort, ähnelt aber keiner Frage: nach Ähnlichkeit fiel er fast immer heraus (Eval 19.12.2026)
    always = lambda f: f["angepinnt"] or f["kategorie"] == "lernstil"  # noqa: E731
    pinned = [f for f in facts if always(f)]
    rest = [f for f in facts if not always(f)]
    if len(facts) > ALL_UNTIL and rest:
        q, m = query_vector(), vectors(rest)
        if q is not None and m is not None:
            sims = m @ q / (np.linalg.norm(m, axis=1) * np.linalg.norm(q) + 1e-9)
            rest = [rest[i] for i in np.argsort(-sims)[:TOP_K]]
        else:  # ohne Suchmodell: die zuletzt benutzten/neuesten
            rest = rest[:TOP_K]
    chosen, used = [], len(BLOCK_HEAD)
    for f in pinned + rest:
        if fast and len(chosen) >= FAST_K:
            break
        if used + len(f["text"]) + 3 > BUDGET_CHARS and chosen:
            break
        chosen.append(f)
        used += len(f["text"]) + 3
    return chosen


# --- Datenbank ---------------------------------------------------------------------


def active(conn: sqlite3.Connection, module_id: int | None = None, anbieter: str | None = None,
           settings: dict | None = None) -> list[dict]:
    """Aktive Erinnerungen, die in diesem Modul gelten; für Cloud-Anbieter ohne „nur lokal“ (oder gar keine)."""
    if anbieter is not None and settings is not None and not settings["memory_cloud"]:
        return []
    rows = conn.execute(
        "SELECT id, text, kategorie, module_id, angepinnt, nur_lokal, vektor, vektor_modell FROM memories "
        "WHERE status = 'aktiv' AND (module_id IS NULL OR module_id = ?) AND (? IS NULL OR nur_lokal = 0) "
        "ORDER BY angepinnt DESC, COALESCE(zuletzt_benutzt, geaendert) DESC, id DESC",
        (module_id, anbieter),
    )
    return [dict(r) for r in rows]


def for_prompt(conn: sqlite3.Connection, settings: dict, module_id: int | None, anbieter: str | None,
               embed: Callable[[list[str]], list[list[float]]], query: str, fast: bool) -> list[dict]:
    """Erinnerungen für eine Antwort (leer, wenn ausgeschaltet); merkt sich, wann sie zuletzt benutzt wurden."""
    if not settings["memory"]:
        return []
    facts = active(conn, module_id, anbieter, settings)
    model = settings["embed_model"]

    def query_vector():
        try:
            return np.asarray(embed([query])[0], dtype=np.float32)
        except Exception:  # Suchmodell gerade nicht da: dann ohne Ähnlichkeit
            return None

    def vectors(rows: list[dict]):
        missing = [f for f in rows if f["vektor"] is None or f["vektor_modell"] != model]
        try:
            if missing:
                for f, v in zip(missing, embed([f["text"] for f in missing]), strict=True):
                    f["vektor"] = np.asarray(v, dtype=np.float32).tobytes()
                with conn:
                    conn.executemany("UPDATE memories SET vektor = ?, vektor_modell = ? WHERE id = ?",
                                     [(f["vektor"], model, f["id"]) for f in missing])
        except Exception:
            return None
        return np.stack([np.frombuffer(f["vektor"], dtype=np.float32) for f in rows])

    chosen = pick(facts, query_vector, vectors, fast)
    if chosen:
        with conn:
            conn.executemany("UPDATE memories SET zuletzt_benutzt = CURRENT_TIMESTAMP WHERE id = ?", [(f["id"],) for f in chosen])
    return [{"id": f["id"], "text": f["text"]} for f in chosen]


def _insert(conn: sqlite3.Connection, text: str, kategorie: str | None, *, quelle: str, module_id: int | None,
            chat_id: int | None, status: str, gesehen: bool, nur_lokal: int | bool = 0, angepinnt: int | bool = 0) -> int:
    text = text.strip()[:MAX_TEXT]
    if not text:
        raise UserError("Bitte einen Text für die Erinnerung eingeben.")
    return conn.execute(
        "INSERT INTO memories (text, kategorie, module_id, quelle, chat_id, status, gesehen, nur_lokal, angepinnt) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (text, kategorie if kategorie in KATEGORIEN else guess_kategorie(text), module_id, quelle, chat_id, status,
         int(gesehen), int(bool(nur_lokal)), int(bool(angepinnt))),
    ).lastrowid


def add(conn: sqlite3.Connection, text: str, kategorie: str | None = None, *, quelle: str = "manuell",
        module_id: int | None = None, chat_id: int | None = None, status: str = "aktiv", gesehen: bool = True,
        nur_lokal: int | bool = 0, angepinnt: int | bool = 0) -> int:
    with conn:
        return _insert(conn, text, kategorie, quelle=quelle, module_id=module_id, chat_id=chat_id, status=status,
                       gesehen=gesehen, nur_lokal=nur_lokal, angepinnt=angepinnt)


def apply(conn: sqlite3.Connection, ops: list[dict], chat_id: int | None, confirm: bool) -> list[int]:
    """Führt geprüfte Operationen aus. confirm: neue Fakten nur als Vorschlag, bis sie sie übernimmt.
    UPDATE und DELETE löschen nichts: der alte Fakt wird „ersetzt“/„archiviert“ (Rückgängig, Eval)."""
    new_ids = []
    status = "vorschlag" if confirm else "aktiv"
    for op in ops:
        if op["op"] == "ADD":
            new_ids.append(add(conn, op["text"], op["kategorie"], quelle="chat", chat_id=chat_id, status=status, gesehen=False))
        elif op["op"] == "UPDATE":
            old = conn.execute("SELECT module_id, nur_lokal, angepinnt FROM memories WHERE id = ?", (op["id"],)).fetchone()
            with conn:
                new = _insert(conn, op["text"], op["kategorie"], quelle="chat", module_id=old["module_id"], chat_id=chat_id,
                              status=status, gesehen=False, nur_lokal=old["nur_lokal"], angepinnt=old["angepinnt"])
                # Mit Bestätigung bleibt der alte Fakt aktiv, bis sie die neue Fassung übernimmt (Zeiger schon gesetzt)
                replaced = "" if confirm else "status = 'ersetzt', "
                conn.execute(f"UPDATE memories SET {replaced}ersetzt_durch = ?, geaendert = CURRENT_TIMESTAMP WHERE id = ?",
                             (new, op["id"]))
            new_ids.append(new)
        elif op["op"] == "DELETE" and not confirm:  # mit Bestätigung: Löschen nur von ihr selbst (vorsichtig)
            with conn:
                conn.execute("UPDATE memories SET status = 'archiviert', gesehen = 0, geaendert = CURRENT_TIMESTAMP WHERE id = ?",
                             (op["id"],))
    return new_ids


# --- Automatisch merken (Hintergrund) ---------------------------------------------

_lock = threading.Lock()  # eine Extraktion nach der anderen


def schedule(app: FastAPI, chat_id: int, delay: float | None = None) -> None:
    """Prüft ihre neuen Nachrichten etwas später, damit die nächste Frage nicht auf das Modell warten muss.
    Kommt vorher eine neue Antwort, beginnt die Wartezeit von vorn (eine Extraktion für mehrere Nachrichten)."""
    if not app.state.memory_background:
        return
    timers = app.state.memory_timers
    if old := timers.pop(chat_id, None):
        old.cancel()
    conn = connect(app.state.db_path)
    try:
        settings = load(conn)
    finally:
        conn.close()
    if not settings["memory"] or settings["memory_auto"] == "aus":
        return
    slow = not (sys.platform == "darwin" and platform.machine() == "arm64")  # wie settings.public „slow_machine“
    wait = delay if delay is not None else (120 if slow else 20)
    timer = threading.Timer(wait, run_extraction, args=(app, chat_id))
    timer.daemon = True
    timers[chat_id] = timer
    timer.start()


def run_extraction(app: FastAPI, chat_id: int) -> list[int]:
    """Lernmodell (immer lokal) prüft ihre noch nicht geprüften Nachrichten in diesem Chat."""
    from . import jobs  # zirkulär: jobs importiert über api auch diesen Router nicht, aber settings

    app.state.memory_timers.pop(chat_id, None)
    if app.state.job_stop.is_set():
        return []
    # Läuft gerade ein Karten-/Glossarauftrag, später noch einmal: auf dem Intel-Mac ginge sonst beides im Schritttempo
    if not jobs._one_at_a_time.acquire(blocking=False):
        schedule(app, chat_id, delay=60)
        return []
    try:
        with _lock:
            conn = connect(app.state.db_path)
            try:
                return _extract_chat(app, conn, chat_id)
            finally:
                conn.close()
    except ProviderError as e:  # Ollama aus o. Ä.: Nachrichten bleiben ungeprüft, nächstes Mal wieder
        log.info("Erinnerungen nicht geprüft: %s", e)
        return []
    except Exception:
        log.exception("Erinnerungen prüfen fehlgeschlagen")
        return []
    finally:
        jobs._one_at_a_time.release()


def _extract_chat(app: FastAPI, conn: sqlite3.Connection, chat_id: int) -> list[int]:
    from .jobs import learning_model

    settings = load(conn)
    if not settings["memory"] or settings["memory_auto"] == "aus":
        return []
    rows = conn.execute("SELECT id, content FROM messages WHERE chat_id = ? AND role = 'user' AND memory_checked = 0 ORDER BY id",
                        (chat_id,)).fetchall()
    texts = [r["content"] for r in rows if needs_check(r["content"]) and not explicit(r["content"])]
    new_ids: list[int] = []
    if texts:
        facts = [{"id": f["id"], "text": f["text"]} for f in active(conn)]
        provider, model = get_provider({**settings, "temperature": EXTRACT_TEMPERATURE}), learning_model(settings)
        ops = extract(lambda messages, schema: provider.complete_json(model, messages, schema), texts[-6:], facts)
        new_ids = apply(conn, ops, chat_id, confirm=settings["memory_auto"] == "fragen")
        for op in ops:
            app.state.track("memory_added" if op["op"] != "DELETE" else "memory_deleted", quelle="automatisch")
    with conn:
        conn.executemany("UPDATE messages SET memory_checked = 1 WHERE id = ?", [(r["id"],) for r in rows])
    return new_ids


def stop(app: FastAPI) -> None:
    for timer in list(app.state.memory_timers.values()):
        timer.cancel()
    app.state.memory_timers.clear()


# --- API ----------------------------------------------------------------------------


class MemoryIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    kategorie: str | None = Field(default=None, pattern=f"^({'|'.join(KATEGORIEN)})$")
    module_id: int | None = None
    chat_id: int | None = None


class MemoryPatch(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=MAX_TEXT)
    kategorie: str | None = Field(default=None, pattern=f"^({'|'.join(KATEGORIEN)})$")
    module_id: int | None = None
    clear_module: bool = False  # module_id auf „gilt überall“ setzen
    nur_lokal: bool | None = None
    angepinnt: bool | None = None
    status: str | None = Field(default=None, pattern="^aktiv$")  # Vorschlag übernehmen
    gesehen: bool | None = None


def _row(conn: sqlite3.Connection, memory_id: int) -> dict:
    row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
    if row is None:
        raise NotFound("Diese Erinnerung gibt es nicht mehr.")
    return _public(row)


def _public(row) -> dict:
    out = {k: row[k] for k in row.keys() if k not in ("vektor", "vektor_modell")}
    out["nur_lokal"], out["angepinnt"], out["gesehen"] = bool(row["nur_lokal"]), bool(row["angepinnt"]), bool(row["gesehen"])
    return out


@router.get("/memories")
def list_memories(s: Store = Depends(store)):
    """Aktive Erinnerungen und Vorschläge (ersetzte/archivierte nur für „Rückgängig“ intern)."""
    rows = s.conn.execute("SELECT * FROM memories WHERE status IN ('aktiv', 'vorschlag') ORDER BY kategorie, id")
    return [_public(r) for r in rows]


@router.get("/memories/neu")
def new_memories(s: Store = Depends(store)):
    """Automatisch Gemerktes, dessen Hinweis sie noch nicht bestätigt hat (Chip im Chat)."""
    rows = s.conn.execute("SELECT * FROM memories WHERE gesehen = 0 AND status IN ('aktiv', 'vorschlag', 'archiviert') ORDER BY id")
    return [_public(r) for r in rows]


@router.post("/memories")
def create_memory(body: MemoryIn, request: Request, s: Store = Depends(store)):
    if body.module_id is not None:
        s.folder(body.module_id)
    memory_id = add(s.conn, body.text, body.kategorie, module_id=body.module_id, chat_id=body.chat_id)
    request.app.state.track("memory_added", quelle="manuell")
    return _row(s.conn, memory_id)


@router.patch("/memories/{memory_id}")
def update_memory(memory_id: int, body: MemoryPatch, s: Store = Depends(store)):
    current = _row(s.conn, memory_id)
    changes: dict[str, object] = {}
    if body.text is not None:
        changes["text"] = body.text.strip()
        changes["vektor"] = None  # neu berechnen, sobald gebraucht
    if body.kategorie is not None:
        changes["kategorie"] = body.kategorie
    if body.module_id is not None:
        s.folder(body.module_id)
        changes["module_id"] = body.module_id
    if body.clear_module:
        changes["module_id"] = None
    for key in ("nur_lokal", "angepinnt", "gesehen"):
        if getattr(body, key) is not None:
            changes[key] = int(getattr(body, key))
    if body.status == "aktiv" and current["status"] == "vorschlag":
        changes["status"] = "aktiv"
        changes["gesehen"] = 1
    if changes:
        with s.conn:
            s.conn.execute(f"UPDATE memories SET {', '.join(f'{k} = ?' for k in changes)}, geaendert = CURRENT_TIMESTAMP WHERE id = ?",
                           (*changes.values(), memory_id))
            if changes.get("status") == "aktiv":  # übernommenes Update ersetzt jetzt erst den alten Fakt
                s.conn.execute("UPDATE memories SET status = 'ersetzt', geaendert = CURRENT_TIMESTAMP "
                               "WHERE ersetzt_durch = ? AND status = 'aktiv'", (memory_id,))
    return _row(s.conn, memory_id)


@router.post("/memories/{memory_id}/undo")
def undo(memory_id: int, request: Request, s: Store = Depends(store)):
    """„Rückgängig“ am Hinweis im Chat: automatisch Gemerktes zurücknehmen (ersetzter/archivierter Fakt gilt wieder)."""
    row = _row(s.conn, memory_id)
    with s.conn:
        if row["status"] == "archiviert":  # automatisch gelöscht → wieder aktiv
            s.conn.execute("UPDATE memories SET status = 'aktiv', gesehen = 1 WHERE id = ?", (memory_id,))
        else:
            s.conn.execute("UPDATE memories SET status = 'aktiv', ersetzt_durch = NULL WHERE ersetzt_durch = ?", (memory_id,))
            s.conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
    request.app.state.track("memory_deleted", quelle="rueckgaengig")
    return {"ok": True}


@router.delete("/memories/{memory_id}")
def delete_memory(memory_id: int, request: Request, s: Store = Depends(store)):
    _row(s.conn, memory_id)
    request.app.state.track("memory_deleted", quelle="manuell")
    return delete_row(request, s.conn, "memories", memory_id)


@router.delete("/memories")
def delete_all(request: Request, s: Store = Depends(store)):
    """Alles vergessen: auch ersetzte, archivierte und berechnete Vektoren (stehen in derselben Zeile)."""
    with s.conn:
        n = s.conn.execute("DELETE FROM memories").rowcount
        s.conn.execute("UPDATE messages SET memories = NULL")
    request.app.state.deleted = {k: v for k, v in request.app.state.deleted.items() if v[0] != "memories"}
    return {"deleted": n}


@router.get("/memories/export")
def export(s: Store = Depends(store)):
    rows = s.conn.execute("SELECT * FROM memories WHERE status IN ('aktiv', 'vorschlag') ORDER BY id")
    data = [{k: v for k, v in _public(r).items() if k not in ("gesehen", "chat_id")} for r in rows]
    return JSONResponse(data, headers={"Content-Disposition": 'attachment; filename="vivi-erinnerungen.json"'})
