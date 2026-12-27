"""Anonyme Nutzungsdaten für den Pilot: wie oft, welche Funktionen, wo es hakt. Niemals Inhalte.

Gezählt und gesendet wird nur mit ihrer Zustimmung (settings.telemetry, Standard: aus). Der Versand läuft nur hier im
Backend, gebündelt beim Start und alle 24 h, an PostHog in der EU; die Oberfläche spricht nie selbst mit PostHog.

Jedes Ereignis und jedes Feld steht in EVENTS mit seinem erlaubten Typ. Erlaubt sind nur Zahlen, Ja/Nein und Werte
aus festen Listen; alles andere (unbekannte Ereignisse, Felder, Texte) wird beim Speichern verworfen. So kann kein
Dateiname, Pfad, Chat-Text oder Name der Nutzerin hineingeraten, auch nicht aus Versehen an einer neuen Stelle.
"""

import json
import logging
import math
import os
import platform
import re
import sqlite3
import sys
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

from .db import connect
from .providers import ANBIETER
from .storage import SEARCHABLE

log = logging.getLogger("studirag.telemetry")
POSTHOG_HOST = "https://eu.i.posthog.com"
# Öffentlicher Projektschlüssel (phc_…): darf nur Ereignisse einliefern, nichts lesen; gehört in die ausgelieferte App
POSTHOG_KEY = os.environ.get("STUDIRAG_POSTHOG_KEY", "phc_tavmv2U39cpSAHNLvRJoThex5KQuS8hQLVhcPT7XiNwB")
SEND_EVERY = 24 * 3600
DROP = object()  # Wert passt nicht: Feld weglassen


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else DROP


def _float(v):
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    return round(float(v), 1) if ok else DROP


def _bool(v):
    return v if isinstance(v, bool) else DROP


def _version(v):
    """Nur Ziffern und Punkte (App-, macOS-, Windows-Version)."""
    return v if isinstance(v, str) and re.fullmatch(r"\d{1,6}(\.\d{1,6}){0,3}", v) else DROP


def free_text(v):
    """Einzige Ausnahme von der Inhaltsregel: was sie selbst ins Rückmeldefeld von Vivi schreibt (mit Hinweis)."""
    return v.strip()[:1000] if isinstance(v, str) and v.strip() else DROP


free_text.free = True


def choice(*values: str, other: str | None = None) -> Callable:
    """Wert aus fester Liste; mit other werden unbekannte Werte zu other statt verworfen (z. B. eigene Modelle)."""
    allowed = set(values)

    def clean(v):
        if not isinstance(v, str):
            return DROP
        v = v.strip().lower()
        return v if v in allowed else (other or DROP)

    clean.values = allowed | ({other} if other else set())  # für Tests: alle möglichen Texte
    return clean


def list_of(item: Callable) -> Callable:
    def clean(v):
        if not isinstance(v, list):
            return DROP
        return sorted({c for c in map(item, v) if c is not DROP})

    clean.item = item
    return clean


MODELS = ("qwen2.5:7b", "qwen2.5:3b", "qwen2.5:1.5b", "qwen3:4b", "qwen3.5:9b", "qwen3.5:4b", "gemma4:e4b", "llama3.1:8b", "llama3.2:3b", "bge-m3", "felix-jura:7b",
          "claude/opus", "claude/sonnet", "claude/haiku", "gemini/pro", "gemini/flash", "chatgpt/standard")
_model_choice = choice(*MODELS, other="andere")


def _model(v):
    return _model_choice(v.removesuffix(":latest")) if isinstance(v, str) else DROP


_model.values = _model_choice.values
AREA = choice("dateien", "chat", "lernen", "karten", "abfrage", "glossar", "einstellungen", "suche", "eingang", "mitschreiben", "notebooks")
EXTENSION = choice(*(e.lstrip(".") for e in SEARCHABLE), "sav", "csv", "zip", other="andere")
ERROR = choice(
    "einlesen_datei_fehlt", "einlesen_lesefehler", "einlesen_absturz", "einlesen_unerwartet",
    "ollama_aus", "lesemodelle_fehlen",
    "modell_nicht_erreichbar", "modell_fehlt", "modell_fehler", "unerwartet",
    "claude_nicht_angemeldet", "claude_kontingent", "gemini_nicht_angemeldet", "gemini_kontingent",
    "chatgpt_nicht_angemeldet", "chatgpt_kontingent",
    "aktion_fehlgeschlagen", "oberflaeche_absturz",
)  # fmt: skip
# Vivi fragt nach: abwechselnd, nach zwei Wochen einmal die Frage „Wie enttäuscht wärst du …“ (sehr/etwas/gar nicht)
FEEDBACK = ("geholfen", "genervt", "enttaeuscht")
WEEK = 7 * 86400
PLACE = choice("einlesen", "chat", "karten", "glossar", "zusammenfassung", "abfrage", "einstellungen", "dateien", "oberflaeche", "sonst")

EVENTS: dict[str, dict[str, Callable]] = {
    "app_start": {
        "version": _version, "os": choice("mac", "windows", "linux"), "os_version": _version,
        "arch": choice("arm64", "x86_64", other="andere"), "ram_gb": _int,
        "chat_modell": _model, "lern_modell": _model, "such_modell": _model,
        "anbieter": choice("ollama", "openai"), "schnellmodus": _bool, "sitzung_nr": _int,
        "module": _int, "dateien": _int, "karten": _int,
    },
    "services_connected": {"dienste": list_of(choice("claude", "gemini", "chatgpt", "exa", "groq", "moodle")), "module_mit_freigabe": _int},
    "update_installed": {"erfolg": _bool},
    "session_end": {"dauer_min": _float, "bereiche": list_of(AREA)},
    "view_opened": {"bereich": AREA},
    "files_added": {"anzahl": _int, "endungen": list_of(EXTENSION), "mb": _float, "ziel": choice("modul", "eingang", "neues_modul", "chat")},
    "indexing_done": {"dateien": _int, "seiten": _int, "dauer_s": _float, "fehler": _int},
    "chat_answer": {
        "erstes_wort_ms": _int, "gesamt_ms": _int, "quellen": _int, "belege": _int, "schnellmodus": _bool, "kurz": _bool, "internet": _bool,
        "modell": _model, "anbieter": choice("lokal", *ANBIETER, other="andere"),
        "nichts_gefunden": _bool, "neustart": _bool, "abgebrochen": _bool, "fehler": _bool,
        "anweisung": _bool,  # eigene Anweisung „So soll Vivi antworten“ gesetzt, nie ihr Text
        "notebook": _bool, "fach": _bool,
        "erinnerungen": _int,  # wie viele Erinnerungen mitgingen (nie welche)
    },
    "memory_added": {"quelle": choice("manuell", "automatisch")},
    "memory_deleted": {"quelle": choice("manuell", "automatisch", "rueckgaengig")},
    "source_clicked": {"herkunft": choice("chat", "suche", "karte", "glossar", "abfrage", "internet"), "position": _int},
    "answer_rated": {"bewertung": choice("up", "down"), "grund": choice("falsch", "unvollstaendig", "falsche_quelle", "zu_langsam", "sprache")},
    "search": {"treffer": _int},
    "cards_generated": {"vorgeschlagen": _int, "erhalten": _int, "gewuenscht": _int, "dauer_s": _float},  # erhalten: vor dem Aussortieren
    "card_draft": {"aktion": choice("uebernommen", "verworfen")},
    "card_reviewed": {"bewertung": choice("gut", "weniger_gut", "verworfen"), "stufe": _int, "rundenende": _bool},
    "quiz_answered": {
        "art": choice("mc", "frei"), "ergebnis": choice("richtig", "teilweise", "falsch", "weiss_nicht"),
        "wartezeit_s": _float, "bewertung_s": _float,
    },
    "glossary_generated": {"anzahl": _int, "erhalten": _int, "dauer_s": _float},
    "summary_generated": {"dauer_s": _float},
    "question_dictated": {"erfolg": _bool, "dauer_s": _float},
    "recording_transcribed": {"weg": choice("lokal", "groq"), "minuten": _int, "dauer_s": _float},
    "moodle_synced": {"erfolg": _bool, "neu": _int, "fehler": _int},
    "youtube_imported": {"erfolg": _bool},
    "note_finished": {"zeichen": _int, "mit_folien": _bool, "folienverweise": _int},
    "inbox_sorted": {"wahl": choice("vorschlag1", "vorschlag2", "anders", "alle"), "anzahl": _int},
    "error": {"code": ERROR, "ort": PLACE},
    "feedback": {"frage": choice(*FEEDBACK), "antwort": choice("sehr", "etwas", "gar_nicht"), "text": free_text},
}  # fmt: skip


def clean(name: str, props: dict) -> dict | None:
    """Nur erlaubte Felder mit erlaubten Werten; None = unbekanntes Ereignis."""
    fields = EVENTS.get(name)
    if fields is None:
        return None
    out = {}
    for key, value in props.items():
        if key in fields and value is not None and (v := fields[key](value)) is not DROP:
            out[key] = v
    return out


class Tracker:
    """Speichert Ereignisse lokal (Tabelle events). Fehler hier stören die App nie."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.session = uuid.uuid4().hex
        self.started = self.last_active = time.time()

    def __call__(self, name: str, **props) -> bool:
        data = clean(name, props)
        if data is None:
            log.warning("Unbekanntes Ereignis verworfen: %s", name)
            return False
        try:
            conn = connect(self.db_path)
            try:
                with conn:
                    _insert(conn, time.time(), self.session, name, data)
            finally:
                conn.close()
            return True
        except Exception:
            log.exception("Ereignis %s nicht gespeichert", name)
            return False

    def end_session(self) -> None:
        """Beim Beenden: Dauer bis zur letzten Statusabfrage der Oberfläche (dann war das Fenster noch offen)."""
        try:
            conn = connect(self.db_path)
            try:
                with conn:
                    _end(conn, self.session, self.started, self.last_active)
            finally:
                conn.close()
        except Exception:
            log.exception("Sitzungsende nicht gespeichert")


def allowed(conn: sqlite3.Connection) -> bool:
    """Hat sie zugestimmt? Ohne Zustimmung wird nichts gezählt, also auch nichts gesendet."""
    row = conn.execute("SELECT value FROM settings WHERE key = 'telemetry'").fetchone()
    return row is not None and json.loads(row[0]) is True


def _insert(conn: sqlite3.Connection, ts: float, session: str, name: str, data: dict) -> None:
    if not allowed(conn):
        return
    conn.execute(
        "INSERT INTO events (ts, session_id, name, props) VALUES (?, ?, ?, ?)", (ts, session, name, json.dumps(data))
    )


def _end(conn: sqlite3.Connection, session: str, started: float, until: float) -> None:
    areas = [json.loads(r[0]).get("bereich") for r in conn.execute(
        "SELECT props FROM events WHERE session_id = ? AND name = 'view_opened'", (session,)
    )]  # fmt: skip
    data = clean("session_end", {"dauer_min": (until - started) / 60, "bereiche": areas})
    _insert(conn, until, session, "session_end", data)


def close_open_sessions(conn: sqlite3.Connection) -> None:
    """Sitzungen ohne Ende (App hart beendet, z. B. Terminal geschlossen): Ende = letztes Ereignis."""
    rows = conn.execute(
        """SELECT session_id, MIN(ts), MAX(ts) FROM events GROUP BY session_id
           HAVING SUM(name = 'session_end') = 0"""
    ).fetchall()
    with conn:
        for session, first, last in rows:
            _end(conn, session, first, last)


def feedback_question(s: dict, trigger: str, now: float) -> str | None:
    """Welche Frage Vivi jetzt stellt, oder None: höchstens 1× pro Woche, nach einer Lernrunde oder ab der 3. Sitzung."""
    if now - s["feedback_last"] < WEEK or (trigger == "start" and s["sessions"] < 3):
        return None
    if not s["feedback_pmf_asked"] and s["first_start"] and now - s["first_start"] >= 2 * WEEK:
        return "enttaeuscht"
    return FEEDBACK[s["feedback_count"] % 2]


class Sender:
    """Schickt ungesendete Ereignisse an PostHog: beim Start, dann alle 24 h. Kein Netz oder Fehler → still später."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="telemetry", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.send_pending()
            self._stop.wait(SEND_EVERY)

    def send_pending(self) -> int:
        """Gibt die Anzahl gesendeter Ereignisse zurück; als gesendet markiert wird erst nach Bestätigung durch PostHog."""
        sent = 0
        try:
            conn = connect(self.db_path)
            try:
                if not allowed(conn) or not POSTHOG_KEY:
                    return 0
                install = _install_id(conn)
                while rows := conn.execute(
                    "SELECT id, ts, session_id, name, props FROM events WHERE sent = 0 ORDER BY id LIMIT 500"
                ).fetchall():
                    _post([_message(install, r) for r in rows])
                    with conn:
                        conn.execute(f"UPDATE events SET sent = 1 WHERE id IN ({','.join('?' * len(rows))})", [r["id"] for r in rows])
                    sent += len(rows)
            finally:
                conn.close()
        except Exception as e:  # offline, Server weg, Schlüssel falsch: beim nächsten Mal wieder
            log.info("Nutzungsdaten nicht gesendet (%s), neuer Versuch später", type(e).__name__)
        return sent


def _install_id(conn: sqlite3.Connection) -> str:
    """Zufällige Installations-ID: zählt dieselbe Installation über mehrere Tage, ohne zu wissen, wer es ist."""
    row = conn.execute("SELECT value FROM settings WHERE key = 'install_id'").fetchone()
    if row and json.loads(row[0]):
        return json.loads(row[0])
    install = str(uuid.uuid4())
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('install_id', ?)", (json.dumps(install),))
    return install


def _message(install: str, row: sqlite3.Row) -> dict:
    return {
        "event": row["name"],
        "distinct_id": install,
        "uuid": str(uuid.uuid5(uuid.NAMESPACE_URL, f"felix/{install}/{row['id']}")),  # gleich bei neuem Versuch: kein Doppel
        "timestamp": datetime.fromtimestamp(row["ts"], timezone.utc).isoformat(),
        "properties": {**json.loads(row["props"]), "sitzung": row["session_id"], "$geoip_disable": True},
    }


def _post(batch: list[dict]) -> None:
    from posthog.request import batch_post  # synchron, wirft bei jedem Fehler; der Client würde nur protokollieren

    batch_post(POSTHOG_KEY, POSTHOG_HOST, batch=batch, timeout=15)


def system_info() -> dict:
    """Betriebssystem, Prozessor und Arbeitsspeicher, auf macOS und Windows."""
    if sys.platform == "darwin":
        os_name, os_version = "mac", platform.mac_ver()[0]
    elif sys.platform == "win32":
        os_name, os_version = "windows", platform.version()  # z. B. 10.0.26100; ab Build 22000 ist es Windows 11
    else:
        os_name, os_version = "linux", platform.release()
    machine = platform.machine().lower()
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x86_64", "amd64": "x86_64"}.get(machine, machine)
    return {"version": version("studirag"), "os": os_name, "os_version": os_version, "arch": arch, "ram_gb": _ram_gb()}


def _ram_gb() -> int | None:
    try:
        if sys.platform == "win32":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "page", "avail_page", "virtual", "avail_virtual", "ext")
                ]

            status = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            total = status.total
        else:
            total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        return round(total / 2**30) or None
    except Exception:
        return None


def error_code(exc: Exception) -> str:
    """Fester Code statt Meldung (Meldungen können Pfade und Modellnamen enthalten)."""
    text = str(exc)
    for label in ("Claude", "Gemini", "ChatGPT"):  # feste Meldungen der CLI-Anbieter (providers.CliProvider)
        if f"{label} ist nicht angemeldet" in text:
            return f"{label.lower()}_nicht_angemeldet"
        if f"{label}-Kontingent" in text:
            return f"{label.lower()}_kontingent"
    if "nicht erreichbar" in text:
        return "modell_nicht_erreichbar"
    if "nicht installiert" in text or "nicht gefunden" in text:
        return "modell_fehlt"
    return "modell_fehler"
