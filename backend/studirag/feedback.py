"""„Fehler oder Idee melden“: Ihre Meldung geht über felixlick.me (worker.js im Website-Repo) als Ticket an Linear.

Hinaus geht nur, was sie selbst schreibt, dazu ihr Name, der Bereich, die Version und bei Fehlern Angaben zum Laptop;
nie Dateinamen, Modulnamen oder das Protokoll. Erst speichern, dann senden: Was nicht ankommt, geht beim nächsten Start raus.
"""

import json
import logging
import os
import sqlite3
import uuid
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, FastAPI
from pydantic import BaseModel, StringConstraints

from . import settings
from .api import store
from .db import connect
from .storage import Store
from .telemetry import system_info

URL = os.environ.get("STUDIRAG_FEEDBACK_URL", "https://felixlick.me/vivi/feedback")  # leer = nie senden (Testinstanz)

router = APIRouter(prefix="/api/feedback")


class Report(BaseModel):
    kind: Literal["fehler", "idee"]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    # feste Liste, damit nie ein Modul- oder Dateiname mitgeht
    page: Literal["Dateien", "Chat", "Karteikarten", "Frag mich ab", "Glossar", "Einstellungen", "Suche", "Eingang", "Notebooks"]


@router.post("/report")
def report(body: Report, s: Store = Depends(store)):
    info = system_info()
    payload = {"id": str(uuid.uuid4()), "kind": body.kind, "body": body.text, "page": body.page,
               "name": settings.load(s.conn)["user_name"], "version": info["version"]}  # fmt: skip
    if body.kind == "fehler":
        payload["device"] = f"{info['os']} {info['os_version']}, {info['arch']}, {info['ram_gb']} GB"
    with s.conn:
        s.conn.execute("INSERT INTO reports (id, payload) VALUES (?, ?)", (payload["id"], json.dumps(payload)))
    return {"sent": send(s.conn, payload["id"])}


def send(conn: sqlite3.Connection, report_id: str) -> bool:
    """Eine gespeicherte Meldung senden; gelöscht wird sie erst, wenn das Ticket sicher da ist."""
    row = conn.execute("SELECT payload FROM reports WHERE id = ?", (report_id,)).fetchone()
    if not URL or not row:
        return False
    with httpx.Client(timeout=httpx.Timeout(15, connect=5), trust_env=False, follow_redirects=False) as client:
        try:
            status = client.post(URL, json=json.loads(row["payload"])).status_code
        except httpx.HTTPError:
            return False
    if status != 204:
        logging.getLogger(__name__).warning("Meldung nicht angenommen (HTTP %s), neuer Versuch beim nächsten Start", status)
        return False
    with conn:
        conn.execute("DELETE FROM reports WHERE id = ?", (report_id,))
    return True


def send_waiting(app: FastAPI) -> None:
    """Beim Start (eigener Thread): was beim letzten Mal nicht ankam."""
    conn = connect(app.state.db_path)
    try:
        for row in conn.execute("SELECT id FROM reports").fetchall():
            send(conn, row["id"])
    finally:
        conn.close()
