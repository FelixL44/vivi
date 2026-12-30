"""Karteikarten: ein Karteikasten pro Modul, Lernen mit „kann ich gut“ / „kann ich weniger gut“ / „verwerfen“.

Karten entstehen auf drei Wegen: vom Modell aus einer Datei vorgeschlagen (als Entwurf, bis sie geprüft sind),
aus einer Chat-Antwort oder von Hand. Beim Lernen kommen immer zuerst die Karten, die sie weniger gut kann.
"""

import sqlite3

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from . import jobs, undo
from .api import store
from .search import label
from .storage import NotFound, Store, UserError

router = APIRouter(prefix="/api")

MAX_LEVEL = 4  # „kann ich gut“ hebt die Stufe bis hierhin, „weniger gut“ setzt sie auf 0
CARDS_PER_BATCH = 5
SCHEMA = {
    "type": "object",
    "properties": {
        "karten": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"frage": {"type": "string"}, "antwort": {"type": "string"}, "abschnitt": {"type": "integer"}},
                "required": ["frage", "antwort", "abschnitt"],
            },
        }
    },
    "required": ["karten"],
}
PROMPT = """Du erstellst Karteikarten zum Lernen für eine {studentin} aus Abschnitten ihrer Unterlagen.

Regeln:
- Erstelle genau {n} Karteikarten, immer auf Deutsch, auch wenn der Text englisch ist.
- Vorderseite („frage“): eine klare, konkrete Frage zu einem wichtigen Begriff, Befund oder Zusammenhang.
- Rückseite („antwort“): die richtige Antwort, kurz (höchstens 2 Sätze), nur aus dem Text. Gib Befunde genau so
  wieder, wie sie im Text stehen; verwechsle nicht, welche Gruppe welches Ergebnis hatte.
- Verwende die üblichen deutschen Fachbegriffe des Fachs (in der Psychologie z. B. „attachment“ = „Bindung“,
  „securely attached“ = „sicher gebunden“).
- „abschnitt“: die Nummer des Abschnitts, aus dem die Karte stammt.
- Keine Fragen zu Abbildungen, Tabellen, Literaturangaben, Seitenzahlen oder Formalien."""


class CardIn(BaseModel):
    front: str = Field(min_length=1, max_length=2000)
    back: str = Field(min_length=1, max_length=5000)
    module_id: int | None = None  # fehlt es, gilt das Modul der Quelle
    file_id: int | None = None
    page: int | None = None


class CardPatch(BaseModel):
    front: str | None = Field(default=None, min_length=1, max_length=2000)
    back: str | None = Field(default=None, min_length=1, max_length=5000)
    accept: bool = False  # Vorschlag des Modells übernehmen


class Review(BaseModel):
    known: bool  # True = kann ich gut, False = kann ich weniger gut


class GenerateIn(BaseModel):
    file_id: int
    count: int = Field(default=10, ge=1, le=30)


def with_source(s: Store, rows) -> list[dict]:
    """Hängt Datei und Seite als anklickbare Quelle an (Karten und Glossar)."""
    cards = []
    for r in rows:
        card = dict(r)
        card["source"] = None
        if r["file_id"] is not None:
            name = s.conn.execute("SELECT name FROM files WHERE id = ?", (r["file_id"],)).fetchone()["name"]
            card["source"] = {"file_id": r["file_id"], "file": name, "page": r["page"], "label": label(name, r["page"], "")}
        cards.append(card)
    return cards


def _card(s: Store, card_id: int) -> dict:
    row = s.conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
    if row is None:
        raise NotFound("Karte nicht gefunden.")
    return with_source(s, [row])[0]


@router.get("/cards")
def list_cards(module_id: int | None = None, status: str = "active", s: Store = Depends(store)):
    """Lernreihenfolge: niedrigste Stufe zuerst, darin nie gesehene und am längsten nicht gesehene zuerst."""
    where, args = "status = ?", [status]
    if module_id is not None:
        where += " AND module_id = ?"
        args.append(module_id)
    rows = s.conn.execute(
        f"SELECT * FROM cards WHERE {where} ORDER BY level, last_seen IS NOT NULL, last_seen, id", args
    ).fetchall()
    return with_source(s, rows)


@router.post("/cards")
def create_card(body: CardIn, s: Store = Depends(store)):
    module_id = body.module_id
    if body.file_id is not None:
        file, _ = s.file(body.file_id)
        module_id = module_id or file["folder_id"]
    if module_id is None:
        raise UserError("Bitte ein Modul wählen, zu dem die Karte gehört.")
    with s.conn:
        card_id = s.conn.execute(
            "INSERT INTO cards (module_id, front, back, file_id, page) VALUES (?, ?, ?, ?, ?)",
            (s.module_of(module_id), body.front.strip(), body.back.strip(), body.file_id, body.page),
        ).lastrowid
    return _card(s, card_id)


@router.patch("/cards/{card_id}")
def update_card(card_id: int, body: CardPatch, request: Request, s: Store = Depends(store)):
    if body.accept and _card(s, card_id)["status"] == "draft":
        request.app.state.track("card_draft", aktion="uebernommen")
    with s.conn:
        for column in ("front", "back"):
            if (value := getattr(body, column)) is not None:
                s.conn.execute(f"UPDATE cards SET {column} = ? WHERE id = ?", (value.strip(), card_id))
        if body.accept:
            s.conn.execute("UPDATE cards SET status = 'active' WHERE id = ?", (card_id,))
    return _card(s, card_id)


@router.delete("/cards/{card_id}")
def delete_card(card_id: int, request: Request, s: Store = Depends(store)):
    if _card(s, card_id)["status"] == "draft":  # verworfene Lernkarten zählt die Oberfläche (card_reviewed)
        request.app.state.track("card_draft", aktion="verworfen")
    return undo.delete(request, s.conn, "cards", card_id)


@router.post("/cards/{card_id}/review")
def review(card_id: int, body: Review, s: Store = Depends(store)):
    _card(s, card_id)
    with s.conn:
        s.conn.execute(
            "UPDATE cards SET level = CASE WHEN ? THEN MIN(level + 1, ?) ELSE 0 END,"
            " last_seen = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id = ?",
            (body.known, MAX_LEVEL, card_id),
        )
    return _card(s, card_id)


@router.post("/cards/generate")
def generate(body: GenerateIn, request: Request, s: Store = Depends(store)):
    """Startet die Erzeugung im Hintergrund; die Karten erscheinen als Entwürfe zum Prüfen."""
    file = jobs.indexed_file(s, body.file_id)
    module_id = s.module_of(file["folder_id"])
    return jobs.start(request.app, "cards", file, module_id, body.count)


def generate_cards(app, job: dict) -> int:
    module_id = job["module_id"]

    def save(conn: sqlite3.Connection, item: dict, source: dict) -> int:
        front, back = str(item.get("frage", "")).strip(), str(item.get("antwort", "")).strip()
        if not front or not back:
            return 0
        existing = conn.execute("SELECT front FROM cards WHERE module_id = ? AND file_id = ?", (module_id, job["file_id"]))
        if any(r[0].casefold() == front.casefold() for r in existing):
            return 0
        conn.execute(
            "INSERT INTO cards (module_id, front, back, file_id, page, status) VALUES (?, ?, ?, ?, ?, 'draft')",
            (module_id, front, back, job["file_id"], source["page"]),
        )
        return 1

    return jobs.over_file(app, job, CARDS_PER_BATCH, PROMPT, SCHEMA, "karten", save)
