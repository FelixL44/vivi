"""Einstellungen (in SQLite) und ihre API: Modell-Server, Modelle, Temperatur, Kontextlänge, Verbindungstest."""

import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from . import fach, updates
from .api import store
from .providers import ANBIETER, CLOUD_MODELS, ClaudeCLI, CodexCLI, GeminiCLI, Ollama, ProviderError, get_provider, loadable, local_url, short
from .storage import Conflict, NotFound, Store, UserError
from .db import connect
from .telemetry import feedback_question, system_info

# Modellvergleich (13.12.2026): bestes Modell bei Belegen und „nichts gefunden“ (vorher qwen2.5:7b).
# shortcut: belegt 7,6 GB in Ollama, auf dem i9 (16 GB) noch ungemessen; passt es dort nicht, hier zurück auf qwen2.5:7b
RECOMMENDED_CHAT_MODEL = "qwen3.5:9b"

# Anzeigenamen in der Oberfläche (Ollama-Name ohne „:latest“ → Name für sie). Fachmodelle („felix-…“) sind eigene
# Fine-Tunes, die mit „ollama create“ angelegt werden (training/); unbekannte Modelle zeigen ihren echten Namen.
MODEL_LABELS = {
    RECOMMENDED_CHAT_MODEL: "Vivi",
    "felix-jura:7b": "Jura-Modell",
    "claude/opus": "Claude Opus", "claude/sonnet": "Claude Sonnet", "claude/haiku": "Claude Haiku",
    "gemini/pro": "Gemini Pro", "gemini/flash": "Gemini Flash", "chatgpt/standard": "ChatGPT",
}


def label(model: str) -> str:
    return MODEL_LABELS.get(short(model), model)


def _missing(model: str, title: str) -> dict:
    """Hinweis für ein fehlendes Modell; Fachmodelle gibt es nicht zum Herunterladen."""
    if short(model).startswith("felix-"):
        return {"title": f"{title} „{label(model)}“ fehlt", "help": "Fachmodelle lassen sich nicht herunterladen. "
                "Wähle ein anderes Modell, z. B. „Vivi“."}
    return {"title": f"{title} „{model}“ fehlt", "help": f"Vivi lädt es von selbst, sobald Ollama läuft (Fortschritt unten links). "
            f"Falls nicht: im Programm „Terminal“ eingeben und Enter drücken: ollama pull {model}"}

DEFAULTS = {
    "provider": "ollama",  # oder "openai" (OpenAI-kompatibler Server)
    "ollama_url": "http://127.0.0.1:11434",
    "openai_url": "",  # z. B. http://127.0.0.1:1234/v1 (LM Studio)
    "openai_api_key": "",
    "groq_api_key": "",  # nur für Aufnahmen, die sie pro Datei ausdrücklich über Groq abschreiben lässt (groq.py)
    "exa_api_key": "",  # Internetsuche im Chat (exa.py)
    "moodle_url": "",  # Moodle ihrer Uni (moodle.py)
    "moodle_token": "",  # Moodle-App-Token, nie zurückgegeben; leer = nicht verbunden
    "moodle_site": "",  # Name der Moodle-Seite zur Anzeige
    "moodle_courses": {},  # Moodle-Kurs-ID (Text) → Modul-ID; nur zugeordnete Kurse werden geholt
    "chat_model": RECOMMENDED_CHAT_MODEL,
    # Karteikarten, Glossar, Abfragen: hier zählt Genauigkeit mehr als Tempo (qwen2.5:3b machte inhaltliche Fehler)
    "cards_model": RECOMMENDED_CHAT_MODEL,
    "embed_model": "bge-m3",
    "temperature": 0.4,  # sachlich, aber nicht eintönig (vorher 0.2)
    "num_ctx": 8192,  # Ollama-Standard (2048–4096) ist für Quellen + Verlauf zu klein
    "fast_mode": False,  # Schnellmodus: 3 statt 5 Quellen und knappe Antworten (für langsame Laptops)
    "short_answers": False,  # kurze Antworten bei gleich vielen Quellen, auch mit Cloud-Modellen (Schalter im Chat)
    "answer_style": "",  # „So soll Vivi antworten“: ihre eigene Anweisung für jeden Chat, auch mit Cloud-Modellen (nie an Exa)
    "web_search": False,  # Internetsuche: Chat sucht bei Exa statt in ihren Unterlagen (Schalter im Chat)
    "theme": "light",  # Darstellung: system | light | dark; Standard hell (Wunsch des Auftraggebers, 12.12.2026)
    "sound": "retro",  # Ton bei richtigen Antworten und geschafften Runden (frontend/src/reward.ts); off = aus
    "user_name": "",  # so spricht Vivi sie an
    "onboarded": False,  # Begrüßung, Einrichtung und Rundgang einmal durchlaufen
    "tour_version": 0,  # zuletzt gesehener Rundgang (Onboarding.tsx TOUR_VERSION); kleiner = „Neu in Vivi“ zeigt nur die neuen Schritte
    "hints_seen": None,  # gesehene Tipps beim ersten Öffnen (Onboarding.tsx HINTS); None = Rundgang vor dem 30.12.2026, keine Tipps
    "sessions": 0,  # Anzahl App-Starts (nur intern, nicht über die API änderbar)
    "first_start": 0.0,  # Unix-Zeit des ersten Starts (intern)
    "feedback_last": 0.0,  # wann Vivi zuletzt nach Rückmeldung gefragt hat (intern, höchstens 1× pro Woche)
    "feedback_count": 0,  # wie oft (intern; die Fragen wechseln sich ab)
    "feedback_pmf_asked": False,  # „Wie enttäuscht wärst du …“ schon gefragt (intern)
    "telemetry": None,  # anonyme Nutzungsstatistik: None = noch nicht gefragt, True/False = ihre Wahl (Standard aus)
    "install_id": "",  # zufällig, beim ersten Senden erzeugt (intern)
    "auto_updates": None,  # Mac-App: beim Öffnen nach Updates suchen; None = noch nicht gefragt (updates.py)
    "update_checked": 0.0,  # wann zuletzt im Netz nachgesehen (intern, höchstens einmal am Tag)
    "update_manifest": None,  # zuletzt geladene, signierte latest.json (intern)
    # Erinnerungen über sie (memory.py)
    "memory": True,  # Erinnerungen benutzen und anlegen
    "memory_auto": "automatisch",  # aus | fragen (erst nach ihrem OK) | automatisch (mit Rückgängig); Wahl per Eval
    "memory_cloud": True,  # auch an Cloud-Modelle (Claude, Gemini, ChatGPT) mitgeben; pro Erinnerung „nur lokal“
    "memory_placement": "user",  # user | system: nur für die Eval (scripts/eval_memory.py), nicht in der Oberfläche
}

router = APIRouter(prefix="/api")


def load(conn: sqlite3.Connection) -> dict:
    stored = {r["key"]: json.loads(r["value"]) for r in conn.execute("SELECT key, value FROM settings")}
    return {**DEFAULTS, **stored}


def save(conn: sqlite3.Connection, changes: dict) -> None:
    with conn:
        conn.executemany(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            [(k, json.dumps(v)) for k, v in changes.items()],
        )


def remote_warning(s: dict) -> str | None:
    """Alte Einstellungen sichtbar lassen, ihre Verwendung aber blockieren."""
    try:
        local_url(s["ollama_url"])
        if s["provider"] == "openai":
            local_url(s["openai_url"])
    except ProviderError:
        return "Die gespeicherte Modell-Adresse wurde blockiert. Vivi nutzt nur Server auf diesem Laptop. Bitte unter Einstellungen eine lokale Adresse eintragen."
    return None


class SettingsIn(BaseModel):
    provider: str | None = Field(default=None, pattern="^(ollama|openai)$")
    ollama_url: str | None = Field(default=None, pattern="^https?://")
    openai_url: str | None = Field(default=None, pattern="^(https?://.*)?$")
    openai_api_key: str | None = None
    groq_api_key: str | None = Field(default=None, max_length=200)  # "" = entfernen
    exa_api_key: str | None = Field(default=None, max_length=200)  # "" = entfernen
    chat_model: str | None = None
    cards_model: str | None = None
    embed_model: str | None = Field(default=None, min_length=1)
    temperature: float | None = Field(default=None, ge=0, le=2)
    num_ctx: int | None = Field(default=None, ge=1024, le=131072)
    fast_mode: bool | None = None
    short_answers: bool | None = None
    answer_style: str | None = Field(default=None, max_length=300)  # "" = keine; jedes Zeichen kostet auf dem i9 Wartezeit
    web_search: bool | None = None
    theme: str | None = Field(default=None, pattern="^(system|light|dark)$")
    sound: str | None = Field(default=None, pattern="^(pling|glocke|marimba|retro|off)$")
    user_name: str | None = Field(default=None, max_length=40)
    onboarded: bool | None = None
    tour_version: int | None = Field(default=None, ge=0, le=100)
    hints_seen: list[Literal["dateien", "eingabe", "modell", "suche", "erinnerungen", "verbindungen", "antworten"]] | None = None
    telemetry: bool | None = None
    auto_updates: bool | None = None
    memory: bool | None = None
    memory_auto: str | None = Field(default=None, pattern="^(aus|fragen|automatisch)$")
    memory_cloud: bool | None = None
    confirm_reindex: bool = False  # Wechsel des Embedding-Modells bewusst bestätigen


def public(s: dict, request: Request) -> dict:
    """Für die Oberfläche: API-Schlüssel nie zurückgeben, nur ob einer gesetzt ist."""
    out = {k: v for k, v in s.items() if k not in ("openai_api_key", "groq_api_key", "exa_api_key", "moodle_token", "update_manifest", "update_checked")}
    out["openai_api_key_set"] = bool(s["openai_api_key"])
    out["groq_api_key_set"] = bool(s["groq_api_key"])
    out["exa_api_key_set"] = bool(s["exa_api_key"])
    out["moodle_connected"] = bool(s["moodle_token"])
    out["remote_warning"] = remote_warning(s)
    out["app_version"] = updates.version(updates.ROOT)
    out["updates_managed"] = updates.managed()  # nur die Mac-App kann Updates einspielen
    out["update_failed"] = bool(os.environ.get("VIVI_UPDATE_FAILED"))
    # Intel-Mac und Windows: Ollama rechnet nur mit dem Prozessor, die Einrichtung fragt „gründlich oder schnell“
    out["slow_machine"] = not (sys.platform == "darwin" and platform.machine() == "arm64")  # Starter hat nach einem Fehlstart zurückgewechselt
    out["data_dir"] = str(request.app.state.modules_dir.parent)
    out["model_labels"] = MODEL_LABELS
    out["anbieter"] = ANBIETER  # für die Ordnerfreigabe
    out["faecher"] = fach.available()
    out["fach_modelle"] = {f: fach.model(f, s) for f in out["faecher"]}  # installiertes Fachmodell oder None
    return out


@router.get("/settings")
def get_settings(request: Request, s: Store = Depends(store)):
    return public(load(s.conn), request)


@router.put("/settings")
def put_settings(body: SettingsIn, request: Request, s: Store = Depends(store)):
    current = load(s.conn)
    changes = body.model_dump(exclude_unset=True, exclude={"confirm_reindex"})
    changes = {k: v for k, v in changes.items() if v is not None}
    if "answer_style" in changes:
        changes["answer_style"] = changes["answer_style"].strip()
    try:
        for key in ("ollama_url", "openai_url"):
            if key in changes and changes[key]:
                changes[key] = local_url(changes[key])
        active_url = f"{changes.get('provider', current['provider'])}_url"
        if "provider" in changes or active_url in changes:
            local_url(changes.get(active_url, current[active_url]))
    except ProviderError as e:
        raise UserError(str(e)) from None
    new_embed = "embed_model" in changes and changes["embed_model"] != current["embed_model"]
    if new_embed and not body.confirm_reindex:
        raise Conflict(
            "Mit einem anderen Embedding-Modell müssen alle Dateien neu indexiert werden. "
            "Das läuft im Hintergrund, kann aber dauern. Bitte bestätigen."
        )
    if changes.get("exa_api_key") == "":  # Schlüssel entfernt: Chat sucht wieder in ihren Unterlagen
        changes["web_search"] = False
    save(s.conn, changes)
    if changes.get("telemetry") is False:  # abgeschaltet: was noch nicht gesendet ist, wird es auch nie
        with s.conn:
            s.conn.execute("DELETE FROM events WHERE sent = 0")
    if new_embed:
        request.app.state.indexer.reindex_all()
    return public(load(s.conn), request)


@router.get("/models")
def models(s: Store = Depends(store)):
    """Installierte Chat-Modelle des gewählten Providers (für das Dropdown)."""
    return get_provider(load(s.conn)).list_models()


@router.post("/settings/check")
def check(request: Request, s: Store = Depends(store)):
    """Verbindungstest; jedes Problem kommt mit einer Anleitung zum Beheben."""
    modules = s.conn.execute("SELECT name, chat_model FROM folders WHERE parent_id IS NULL AND chat_model IS NOT NULL ORDER BY name").fetchall()
    found = problems(load(s.conn), modules)
    if found and (error := request.app.state.pull["error"]):  # sonst verspräche „lädt es von selbst“ zu viel
        found.append({"title": "Das Laden hat zuletzt nicht geklappt", "help": error})
    indexer = request.app.state.indexer
    if indexer.problem:
        if not found:  # nie „Alles bereit“, solange oben steht, dass das Einlesen klemmt
            found = [{"title": "Vivi kann gerade keine Dateien einlesen", "help": indexer.problem}]
        indexer.wake()  # gleich neu versuchen statt erst in 15 s: vielleicht ist es schon behoben
    return {"problems": found}


def problems(s: dict, modules=()) -> list[dict]:
    if warning := remote_warning(s):
        return [{"title": "Modell-Adresse blockiert", "help": warning}]
    found = []
    try:
        tags = httpx.get(f"{local_url(s['ollama_url'])}/api/tags", timeout=5, trust_env=False, follow_redirects=False).json()["models"]
        installed = {short(m["name"]) for m in tags}
    except (httpx.HTTPError, ValueError, KeyError):
        return [
            {
                "title": "Ollama läuft nicht",
                "help": "Öffne die App „Ollama“ (Programme-Ordner). Oben in der Menüleiste erscheint dann ein Lama-Symbol. "
                "Ist Ollama noch nicht installiert: ollama.com öffnen, herunterladen, installieren. "
                f"Läuft Ollama, aber der Fehler bleibt, prüfe die Adresse ({s['ollama_url']}).",
            }
        ]
    if short(s["embed_model"]) not in installed:
        found.append(_missing(s["embed_model"], "Das Suchmodell"))
    if not s["chat_model"]:
        found.append({"title": "Kein Chat-Modell gewählt", "help": "Wähle oben in den Einstellungen ein Chat-Modell aus."})
    elif s["provider"] == "ollama" and short(s["chat_model"]) not in installed:
        found.append(_missing(s["chat_model"], "Das Chat-Modell"))
    elif s["provider"] == "ollama":
        try:
            Ollama(s).thinks(s["chat_model"])  # Denkmodelle laufen ohne Denken (providers.chat_stream); prüft Cloud-Modelle
        except ProviderError as e:  # z. B. Cloud-Modell: dann sendet Vivi damit nichts
            found.append({"title": f"„{s['chat_model']}“ kann Vivi nicht verwenden", "help": str(e)})
    elif s["provider"] == "openai":
        try:
            installed = set(get_provider(s).list_models())
            if s["chat_model"] not in installed:
                found.append({"title": f"Der Server kennt das Modell „{s['chat_model']}“ nicht", "help": "Wähle ein Modell aus der Liste."})
        except ProviderError as e:
            return [*found, {"title": "Der Chat-Server antwortet nicht", "help": str(e)}]
    if s["provider"] == "ollama" and s["cards_model"] and short(s["cards_model"]) not in installed:
        found.append(_missing(s["cards_model"], "Das Modell für Karteikarten, Glossar und Abfragen"))
    for m in modules:
        model = m["chat_model"]
        if model not in CLOUD_MODELS and (short(model) if s["provider"] == "ollama" else model) not in installed:
            found.append({"title": f"Das Modell für „{m['name']}“ fehlt ({label(model)})",
                          "help": _missing(model, "")["help"] if s["provider"] == "ollama" and loadable(model)
                          else "Wähle unter „Pro Modul“ ein anderes Modell oder „wie oben“."})
    return found


class PromptIn(BaseModel):
    trigger: str = Field(pattern="^(start|runde)$")  # App-Start oder geschaffte Lernrunde


@router.post("/feedback/prompt")
def feedback_prompt(body: PromptIn, s: Store = Depends(store)):
    """Soll Vivi jetzt nach Rückmeldung fragen? Wenn ja, zählt die Frage als gestellt (auch wenn sie „Jetzt nicht“ sagt)."""
    current = load(s.conn)
    now = time.time()
    question = feedback_question(current, body.trigger, now)
    if question and current["telemetry"] is not True:
        question = None  # ohne Statistik käme ihre Antwort nirgends an
    if question:
        save(s.conn, {
            "feedback_last": now, "feedback_count": current["feedback_count"] + (question != "enttaeuscht"),
            "feedback_pmf_asked": current["feedback_pmf_asked"] or question == "enttaeuscht",
        })  # fmt: skip
    return {"question": question}


@router.get("/connections")
def connections(s: Store = Depends(store)):
    """Status der Verbindungen (Einstellungen → Verbindungen); Schlüssel werden nie zurückgegeben."""
    cfg = load(s.conn)
    clis = {name: cli() for name, cli in CLI_LOGINS.items()}
    return {
        **{name: {"installed": bool(cli.exe), "logged_in": cli.logged_in()} for name, cli in clis.items()},
        "exa": bool(cfg["exa_api_key"]),
        "groq": bool(cfg["groq_api_key"]),
        "moodle": bool(cfg["moodle_token"]),
    }


# Anmelden im Terminal mit ihrem Abo: Gemini fragt beim ersten Start nach dem Google-Konto, Codex mit „login“
CLI_LOGINS = {"claude": ClaudeCLI, "gemini": GeminiCLI, "chatgpt": CodexCLI}
LOGIN_ARGS = {"claude": "auth login", "gemini": "", "chatgpt": "login"}


@router.post("/connections/{name}/login")
def cli_login(name: str):
    """Öffnet das Terminal mit dem Anmeldebefehl der CLI (Anmeldung im Browser). Fester Befehl, kein Text von außen."""
    if name not in CLI_LOGINS:
        raise NotFound("Diese Verbindung gibt es nicht.")
    cli = CLI_LOGINS[name]()
    command = f"{cli.exe_name} {LOGIN_ARGS[name]}".strip()
    if not cli.exe:
        raise UserError(f"{cli.label} ist noch nicht installiert.")
    if sys.platform != "darwin" or any(c in cli.exe for c in "'\"\\"):
        raise UserError(f"Bitte im Terminal eingeben: {command}")
    script = f"tell application \"Terminal\" to do script \"'{cli.exe}' {LOGIN_ARGS[name]}\""
    subprocess.run(["osascript", "-e", script, "-e", 'tell application "Terminal" to activate'], timeout=10, check=False)
    return {"ok": True}


def report_services(app) -> None:
    """Statistik: welche Dienste verbunden sind und wie viele Module etwas freigeben, nie Konten oder Namen.
    Eigener Thread beim Start, weil die Anmeldeprüfung der CLIs Sekunden dauern kann."""
    conn = connect(app.state.db_path)
    try:
        cfg = load(conn)
        # Kam nach ihrer Zustimmung dazu: erst zählen, wenn „Neu in Vivi“ (Rundgang 3) es ihr gesagt hat
        if cfg["telemetry"] is not True or cfg["tour_version"] < 3:
            return
        s = Store(conn, app.state.modules_dir)
        shared = {s.module_of(r["id"]) for r in conn.execute("SELECT id FROM folders WHERE freigabe IS NOT NULL AND freigabe != '[]'")}
        services = [name for name, cli in CLI_LOGINS.items() if cli().logged_in()]
        services += [name for name, key in (("exa", "exa_api_key"), ("groq", "groq_api_key"), ("moodle", "moodle_token")) if cfg[key]]
        app.state.track("services_connected", dienste=services, module_mit_freigabe=len(shared))
    finally:
        conn.close()


# Mac-App und Vivi..app schreiben nach ~/Library/Logs, der Windows-Installer nach %LOCALAPPDATA%\Vivi (macos/launcher.py)
LOG = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Vivi/Vivi.log" if sys.platform == "win32" else Path.home() / "Library/Logs/Vivi.log"
LOG_TAIL = 64 * 1024  # Bytes vom Ende des Protokolls


@router.get("/report")
def report(request: Request, s: Store = Depends(store)):
    """Einstellungen → „Protokoll“: Systeminfo, Modelle, Zustand und das Ende des Protokolls als Text. Vivi verschickt
    nichts; sie sieht den Text vorher und kann ihn kürzen. Das Protokoll enthält Datei- und Ordnernamen."""
    cfg, info = load(s.conn), system_info()
    counts = {r[0]: r[1] for r in s.conn.execute("SELECT status, COUNT(*) FROM files GROUP BY status")}
    lines = [
        f"Vivi {info['version']} · {info['os']} {info['os_version']} · {info['arch']} · {info['ram_gb']} GB RAM",
        f"Modelle: Chat {cfg['chat_model']} · Lernen {cfg['cards_model']} · Suche {cfg['embed_model']} · Server {cfg['provider']}",
        f"Schnell: {'an' if cfg['fast_mode'] else 'aus'} · Dateien: {counts or 'keine'}",
        f"Hinweis der App: {request.app.state.indexer.problem or 'keiner'}",
        "",
    ]
    if LOG.exists():
        start = max(0, LOG.stat().st_size - LOG_TAIL)
        with LOG.open("rb") as f:
            f.seek(start)
            tail = f.read().decode("utf8", "replace").splitlines()[1 if start else 0:]  # abgeschnittene erste Zeile weglassen
        lines += ["--- Protokoll (Ende) ---", *tail]
    else:
        lines.append("(kein Protokoll gefunden)")
    return {"text": "\n".join(lines).replace(str(Path.home()), "~")}
