"""Löschen mit „Rückgängig“ für Karten, Begriffe und Erinnerungen.

Gelöscht wird sofort (auch wenn Vivi gleich danach beendet wird). Die Zeile bleibt nur im Speicher, bis sie
zurückgeholt oder Vivi geschlossen wird.
"""

import sqlite3

from fastapi import APIRouter, Depends, Request

from .api import store
from .storage import Conflict, NotFound, Store

router = APIRouter(prefix="/api")
KEEP = 50  # so viele letzte Löschungen merkt sich Vivi


def delete(request: Request, conn: sqlite3.Connection, table: str, row_id: int) -> dict:
    """Löscht die Zeile und gibt die Nummer für POST /api/undo/{nummer} zurück. `table` kommt nur aus dem Code."""
    kept = request.app.state.deleted
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()
    with conn:
        conn.execute(f"DELETE FROM {table} WHERE id = ?", (row_id,))
    key = max(kept, default=0) + 1
    kept[key] = (table, dict(row))
    kept.pop(key - KEEP, None)
    return {"ok": True, "undo": key}


@router.post("/undo/{key}")
def undo(key: int, request: Request, s: Store = Depends(store)):
    kept = request.app.state.deleted
    if key not in kept:
        raise NotFound("Das lässt sich nicht mehr zurückholen.")
    table, row = kept[key]
    if s.conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (row["id"],)).fetchone():
        row = {**row, "id": None}  # SQLite hat die Nummer inzwischen neu vergeben
    for column, target in (("file_id", "files"), ("chat_id", "chats")):  # inzwischen gelöscht → wie ON DELETE SET NULL
        if row.get(column) and not s.conn.execute(f"SELECT 1 FROM {target} WHERE id = ?", (row[column],)).fetchone():
            row = {**row, column: None}
    try:
        with s.conn:
            row_id = s.conn.execute(
                f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values())
            ).lastrowid
    except sqlite3.IntegrityError:
        if row["module_id"] and not s.conn.execute("SELECT 1 FROM folders WHERE id = ?", (row["module_id"],)).fetchone():
            raise Conflict("Das Modul dazu gibt es nicht mehr.") from None
        raise Conflict("Den Eintrag gibt es inzwischen schon wieder.") from None
    kept.pop(key, None)
    return {"id": row_id}
