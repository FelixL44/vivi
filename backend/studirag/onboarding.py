"""Einrichtung in der App: Läuft Ollama? Sind die Modelle da? Fehlende Modelle lädt Vivi mit Fortschrittsanzeige.

Ollama selbst muss sie von Hand installieren (eine App darf keine Programme installieren), den Rest erledigt ein Knopf.
"""

import json
import threading
import time

import httpx
from fastapi import APIRouter, Depends, Request

from .api import store
from .db import connect
from .providers import ProviderError, loadable, local_url, short
from .settings import load
from .storage import Store, UserError

router = APIRouter(prefix="/api")
AUTO_CHECK = 30  # Sekunden zwischen zwei Prüfungen, ob Modelle fehlen (auto_pull)
RETRY_AFTER = 600  # nach einem Fehler (z. B. kein Internet) erst später wieder versuchen
SIZES = {"bge-m3": "1,2 GB", "qwen3.5:9b": "6,6 GB", "qwen2.5:7b": "4,7 GB", "qwen2.5:3b": "1,9 GB", "llama3.1:8b": "4,9 GB"}


def needed(conn, settings: dict) -> list[tuple[str, str]]:
    """(Modell, wofür) in Ladereihenfolge: das Suchmodell zuerst, dann kann das Einlesen schon anfangen."""
    wanted = [(settings["embed_model"], "Suchmodell")]
    if settings["provider"] == "ollama":
        wanted += [(settings["chat_model"], "Sprachmodell"), (settings["cards_model"], "Lernmodell")]
        own = conn.execute("SELECT name, chat_model FROM folders WHERE parent_id IS NULL AND chat_model IS NOT NULL ORDER BY name")
        wanted += [(m["chat_model"], f"Modell für „{m['name']}“") for m in own if loadable(m["chat_model"])]
    found: dict[str, tuple[str, str]] = {}
    for model, role in wanted:
        if model and short(model) not in found:
            found[short(model)] = (model, role)
    return list(found.values())


def installed(url: str) -> set[str] | None:
    """Modelle in Ollama; None = Ollama läuft nicht."""
    url = local_url(url)
    try:
        return {short(m["name"]) for m in httpx.get(f"{url}/api/tags", timeout=5, trust_env=False, follow_redirects=False).json()["models"]}
    except (httpx.HTTPError, ValueError, KeyError):
        return None


@router.get("/setup")
def status(request: Request, s: Store = Depends(store)):
    settings = load(s.conn)
    have = installed(settings["ollama_url"])
    models = [
        {"name": model, "role": role, "size": SIZES.get(short(model)), "installed": have is not None and short(model) in have}
        for model, role in needed(s.conn, settings)
    ]
    return {"ollama": have is not None, "models": models, "pull": request.app.state.pull}


@router.post("/setup/pull")
def pull(request: Request, s: Store = Depends(store)):
    """Lädt alle fehlenden Modelle nacheinander im Hintergrund; den Fortschritt zeigt GET /api/setup."""
    state = request.app.state.pull
    if state["running"]:
        return state
    settings = load(s.conn)
    have = installed(settings["ollama_url"])
    if have is None:
        raise UserError("Ollama läuft nicht. Bitte zuerst Ollama öffnen.")
    start_pull(state, settings, missing(needed(s.conn, settings), have))
    return state


def missing(wanted: list[tuple[str, str]], have: set[str]) -> list[str]:
    """Fehlende Modelle, die sich laden lassen."""
    return [m for m, _ in wanted if short(m) not in have and loadable(m)]


def start_pull(state: dict, settings: dict, models: list[str]) -> None:
    state.update(running=True, model=None, completed=0, total=0, error=None)
    threading.Thread(target=_pull_all, args=(state, settings["ollama_url"].rstrip("/"), models), daemon=True).start()


def check_and_pull(app) -> list[str]:
    """Fehlt ein Modell und läuft Ollama, wird es geladen; gibt die gestarteten Modelle zurück."""
    state = app.state.pull
    if state["running"] or (state["error"] and time.time() - state.get("error_at", 0) < RETRY_AFTER):
        return []
    conn = connect(app.state.db_path)
    try:
        settings = load(conn)
        wanted = needed(conn, settings)
    finally:
        conn.close()
    try:
        have = installed(settings["ollama_url"])
    except ProviderError:  # blockierte, nicht lokale Adresse: zeigt remote_warning
        return []
    models = missing(wanted, have) if have is not None else []
    if models:
        start_pull(state, settings, models)
    return models


def auto_pull(app) -> None:
    """Wer in der Einrichtung „Später“ klickt oder Ollama erst danach installiert, bekam die Modelle nie
    und die erste Frage scheiterte (i9-Test 15.12.2026). Jetzt lädt Vivi sie selbst, sobald Ollama läuft."""
    while True:
        check_and_pull(app)
        if app.state.job_stop.wait(AUTO_CHECK):
            return


def _pull_all(state: dict, url: str, models: list[str]) -> None:
    try:
        url = local_url(url)
        for model in models:
            state.update(model=model, completed=0, total=0)
            # Ollama meldet den Fortschritt zeilenweise als JSON, je Teil der Datei mit total/completed
            with httpx.stream("POST", f"{url}/api/pull", json={"model": model}, timeout=httpx.Timeout(10, read=600), trust_env=False, follow_redirects=False) as r:
                if r.status_code != 200:
                    state["error"] = f"Ollama konnte „{model}“ nicht laden (Fehler {r.status_code})."
                    continue  # die übrigen Modelle trotzdem laden
                for line in r.iter_lines():
                    event = json.loads(line) if line.strip() else {}
                    if "error" in event:
                        state["error"] = f"Ollama konnte „{model}“ nicht laden: {event['error']}"
                        break
                    if event.get("total"):
                        state.update(completed=event.get("completed", 0), total=event["total"])
    except ProviderError as e:
        state["error"] = str(e)
    except (httpx.HTTPError, ValueError):
        state["error"] = "Das Laden wurde unterbrochen. Ist das Internet verbunden? Bitte noch einmal versuchen."
    finally:
        state.update(running=False, model=None, error_at=time.time() if state["error"] else 0)
