"""Glossar: Fachbegriffe mit kurzer Definition und Quelle, pro Modul; vom Modell gesammelt oder von Hand."""

import sqlite3

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from . import jobs, undo
from .api import store
from .cards import with_source
from .storage import Conflict, NotFound, Store, UserError

router = APIRouter(prefix="/api")

TERMS_PER_BATCH = 8
SCHEMA = {
    "type": "object",
    "properties": {
        "begriffe": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"begriff": {"type": "string"}, "definition": {"type": "string"}, "abschnitt": {"type": "integer"}},
                "required": ["begriff", "definition", "abschnitt"],
            },
        }
    },
    "required": ["begriffe"],
}
PROMPT = """Du sammelst Fachbegriffe für das Glossar einer {studentin} aus Abschnitten ihrer Unterlagen.

Regeln:
- Höchstens {n} Begriffe, nur echte Fachbegriffe, Theorien, Effekte oder Methoden; keine Personen, keine Allerweltswörter.
- „begriff“: immer der übliche deutsche Fachbegriff. Ist der Text englisch, steht der englische Begriff in Klammern
  dahinter, z. B. „Bindungsrepräsentation (attachment representation)“, „Ereigniskorrelierte Potenziale (event-related potentials)“.
- Verwende die üblichen deutschen Fachbegriffe des Fachs (in der Psychologie z. B. „attachment“ = „Bindung“,
  „caregiver“ = „Bezugsperson“, „facial expression“ = „Gesichtsausdruck“).
- „definition“: ein bis zwei Sätze auf Deutsch, nur mit dem, was im Text steht; nichts dazuerfinden.
- Keine Begriffe aus Literaturverzeichnis, Danksagung oder Titeln zitierter Arbeiten.
- „abschnitt“: die Nummer des Abschnitts, aus dem der Begriff stammt."""


class TermIn(BaseModel):
    term: str = Field(min_length=1, max_length=200)
    definition: str = Field(min_length=1, max_length=3000)
    module_id: int | None = None
    file_id: int | None = None
    page: int | None = None


class TermPatch(BaseModel):
    term: str | None = Field(default=None, min_length=1, max_length=200)
    definition: str | None = Field(default=None, min_length=1, max_length=3000)


class GenerateIn(BaseModel):
    file_id: int
    count: int = Field(default=15, ge=1, le=50)


def _term(s: Store, term_id: int) -> dict:
    row = s.conn.execute("SELECT * FROM glossary WHERE id = ?", (term_id,)).fetchone()
    if row is None:
        raise NotFound("Begriff nicht gefunden.")
    return with_source(s, [row])[0]


@router.get("/glossary")
def list_terms(module_id: int | None = None, s: Store = Depends(store)):
    where, args = ("WHERE module_id = ?", [module_id]) if module_id is not None else ("", [])
    return with_source(s, s.conn.execute(f"SELECT * FROM glossary {where} ORDER BY term", args).fetchall())


@router.post("/glossary")
def create_term(body: TermIn, s: Store = Depends(store)):
    module_id = body.module_id
    if body.file_id is not None:
        module_id = module_id or s.file(body.file_id)[0]["folder_id"]
    if module_id is None:
        raise UserError("Bitte ein Modul wählen, zu dem der Begriff gehört.")
    try:
        with s.conn:
            term_id = s.conn.execute(
                "INSERT INTO glossary (module_id, term, definition, file_id, page) VALUES (?, ?, ?, ?, ?)",
                (s.module_of(module_id), body.term.strip(), body.definition.strip(), body.file_id, body.page),
            ).lastrowid
    except sqlite3.IntegrityError:
        raise Conflict(f"„{body.term.strip()}“ steht schon im Glossar.") from None
    return _term(s, term_id)


@router.patch("/glossary/{term_id}")
def update_term(term_id: int, body: TermPatch, s: Store = Depends(store)):
    _term(s, term_id)
    try:
        with s.conn:
            for column in ("term", "definition"):
                if (value := getattr(body, column)) is not None:
                    s.conn.execute(f"UPDATE glossary SET {column} = ? WHERE id = ?", (value.strip(), term_id))
    except sqlite3.IntegrityError:
        raise Conflict(f"„{body.term}“ steht schon im Glossar.") from None
    return _term(s, term_id)


@router.delete("/glossary/{term_id}")
def delete_term(term_id: int, request: Request, s: Store = Depends(store)):
    _term(s, term_id)
    return undo.delete(request, s.conn, "glossary", term_id)


@router.post("/glossary/generate")
def generate(body: GenerateIn, request: Request, s: Store = Depends(store)):
    """Sammelt Begriffe im Hintergrund; sie landen direkt im Glossar (Dubletten werden übersprungen)."""
    file = jobs.indexed_file(s, body.file_id)
    module_id = s.module_of(file["folder_id"])
    return jobs.start(request.app, "glossary", file, module_id, body.count)


def generate_terms(app, job: dict) -> int:
    module_id = job["module_id"]

    def save(conn: sqlite3.Connection, item: dict, source: dict) -> int:
        term, definition = str(item.get("begriff", "")).strip(), str(item.get("definition", "")).strip()
        if not term or not definition:
            return 0
        return conn.execute(
            "INSERT OR IGNORE INTO glossary (module_id, term, definition, file_id, page) VALUES (?, ?, ?, ?, ?)",
            (module_id, term, definition, job["file_id"], source["page"]),
        ).rowcount

    return jobs.over_file(app, job, TERMS_PER_BATCH, PROMPT, SCHEMA, "begriffe", save)
