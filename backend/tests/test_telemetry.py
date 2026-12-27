"""Nutzungsdaten: nur Ereignisse und Werte aus der Positivliste, nie Inhalte."""

import json

import pytest
from conftest import upload

from studirag import settings, telemetry
from studirag.db import connect
from studirag.telemetry import EVENTS, WEEK, clean, feedback_question

SECRET = "Lea Geheim VL05_Trauma.pdf /Users/lea/Uni"


def stored(c) -> list[dict]:
    return c.get("/api/events?limit=500").json()


def test_unknown_events_fields_and_values_are_dropped():
    assert clean("datei_geoeffnet", {"name": SECRET}) is None
    assert clean("search", {"treffer": 3, "frage": SECRET}) == {"treffer": 3}
    assert clean("search", {"treffer": "3"}) == {}  # Zahl als Text: weg
    assert clean("search", {"treffer": True}) == {}  # bool ist in Python auch ein int
    assert clean("files_added", {"endungen": ["PDF", "docx", "exe", SECRET], "ziel": SECRET}) == {"endungen": ["andere", "docx", "pdf"]}
    assert clean("app_start", {"chat_modell": "qwen2.5:7b", "such_modell": "bge-m3:latest", "lern_modell": SECRET}) == {
        "chat_modell": "qwen2.5:7b", "such_modell": "bge-m3", "lern_modell": "andere",
    }  # fmt: skip
    assert clean("app_start", {"os_version": "15.6.1", "version": "1.0 beta"}) == {"os_version": "15.6.1"}
    assert clean("app_start", {"chat_modell": "felix-jura:7b"}) == {"chat_modell": "felix-jura:7b"}  # Fachmodell zählt einzeln


@pytest.mark.parametrize("name,field", [(n, f) for n, fields in EVENTS.items() for f in fields])
def test_no_field_can_hold_free_text(name, field):
    """Jedes Feld: beliebiger Text wird verworfen oder auf einen festen Wert abgebildet, nie übernommen."""
    spec = EVENTS[name][field]
    if getattr(spec, "free", False):
        return  # Rückmeldefeld, siehe test_only_feedback_text_is_free
    fixed = getattr(spec, "values", None) or getattr(getattr(spec, "item", None), "values", set())  # Liste: ihre Einträge
    for value in (SECRET, [SECRET], "x" * 300, {"text": SECRET}):
        out = clean(name, {field: value}).get(field)
        assert all(v in fixed for v in (out if isinstance(out, list) else [] if out is None else [out]))


@pytest.mark.usefixtures("telemetry_on", "paragraphs_as_pages")
def test_real_use_stores_no_content(client):
    upload(client, {"Geheim Modul/Notizen/Lea Trauma.txt": "Absatz eins über Bindung.\n\nAbsatz zwei."})
    client.post("/api/search", json={"query": SECRET})
    client.post("/api/events", json={"name": "files_added", "props": {"anzahl": 1, "endungen": ["txt"], "ziel": SECRET}})
    assert client.post("/api/events", json={"name": "spion", "props": {}}).json() == {"ok": False}

    events = stored(client)
    names = {e["name"] for e in events}
    assert {"app_start", "indexing_done", "search", "files_added"} <= names
    done = next(e for e in events if e["name"] == "indexing_done")["props"]
    assert done["dateien"] == 1 and done["seiten"] == 2 and done["fehler"] == 0
    start = next(e for e in events if e["name"] == "app_start")["props"]
    assert start["os"] in ("mac", "windows", "linux") and start["ram_gb"] > 0 and start["sitzung_nr"] == 1
    text = json.dumps(events, ensure_ascii=False)
    for word in ("Lea", "Geheim", "Trauma", "Bindung", "Users", "VL05"):
        assert word not in text


@pytest.mark.usefixtures("telemetry_on")
def test_connected_services_are_counted_only_after_she_was_told(client, monkeypatch):
    class Cli:
        def __init__(self, on):
            self.on = on

        def logged_in(self):
            return self.on

    monkeypatch.setattr(settings, "CLI_LOGINS", {"claude": lambda: Cli(True), "gemini": lambda: Cli(False)})
    module = client.post("/api/folders", json={"name": "Geheim"}).json()["id"]
    client.patch(f"/api/folders/{module}", json={"freigabe": ["anthropic"]})
    client.put("/api/settings", json={"exa_api_key": "GEHEIM-SCHLUESSEL", "tour_version": 2})
    settings.report_services(client.app)
    assert not [e for e in stored(client) if e["name"] == "services_connected"]
    client.put("/api/settings", json={"tour_version": 3})
    settings.report_services(client.app)
    (event,) = [e for e in stored(client) if e["name"] == "services_connected"]
    assert event["props"] == {"dienste": ["claude", "exa"], "module_mit_freigabe": 1}


@pytest.mark.usefixtures("telemetry_on")
def test_open_sessions_get_an_end_at_next_start(client, data_dir):
    client.post("/api/events", json={"name": "view_opened", "props": {"bereich": "chat"}})
    db = data_dir / ".studirag/studirag.db"
    conn = connect(db)
    try:  # wie nach hartem Beenden: ohne session_end
        telemetry.close_open_sessions(conn)
        row = conn.execute("SELECT props FROM events WHERE name = 'session_end'").fetchone()
    finally:
        conn.close()
    assert json.loads(row["props"])["bereiche"] == ["chat"]


@pytest.mark.usefixtures("telemetry_on")
def test_session_end_on_shutdown(client):
    client.post("/api/events", json={"name": "view_opened", "props": {"bereich": "karten"}})
    client.app.state.track.end_session()
    end = next(e for e in stored(client) if e["name"] == "session_end")["props"]
    assert end["bereiche"] == ["karten"] and end["dauer_min"] >= 0


def test_system_info_has_ram_and_os():
    info = telemetry.system_info()
    assert clean("app_start", info) == info  # alles davon passt durch die Positivliste


def test_only_feedback_text_is_free():
    """Einzige Ausnahme: was sie selbst in Vivi' Rückfrage schreibt."""
    free = {(n, f) for n, fields in EVENTS.items() for f, spec in fields.items() if getattr(spec, "free", False)}
    assert free == {("feedback", "text")}
    assert clean("feedback", {"frage": "genervt", "text": "  Das Laden dauert  "}) == {"frage": "genervt", "text": "Das Laden dauert"}


def test_vivi_asks_at_most_weekly_after_a_round_or_from_the_third_session():
    first = 1_800_000_000.0  # Unix-Zeit, Herbst 2027
    s = {"feedback_last": 0.0, "feedback_count": 0, "feedback_pmf_asked": False, "first_start": first, "sessions": 2}
    now = first + 3600
    assert feedback_question(s, "start", now) is None  # erst ab der 3. Sitzung
    assert feedback_question(s, "runde", now) == "geholfen"
    assert feedback_question({**s, "sessions": 3}, "start", now) == "geholfen"
    assert feedback_question({**s, "feedback_last": now - 3600}, "runde", now) is None  # diese Woche schon gefragt
    assert feedback_question({**s, "feedback_count": 1}, "runde", now) == "genervt"
    later = first + 2 * WEEK
    assert feedback_question(s, "runde", later) == "enttaeuscht"
    assert feedback_question({**s, "feedback_pmf_asked": True}, "runde", later) == "geholfen"


@pytest.mark.usefixtures("telemetry_on")
def test_prompt_counts_as_asked(client):
    assert client.post("/api/feedback/prompt", json={"trigger": "start"}).json() == {"question": None}  # 1. Sitzung
    assert client.post("/api/feedback/prompt", json={"trigger": "runde"}).json() == {"question": "geholfen"}
    assert client.post("/api/feedback/prompt", json={"trigger": "runde"}).json() == {"question": None}  # nächste Woche


def test_prompt_only_with_statistics(client):
    """Ohne Zustimmung fragt Vivi nicht nach: die Antwort käme nirgends an."""
    assert client.post("/api/feedback/prompt", json={"trigger": "runde"}).json() == {"question": None}


def test_nothing_is_counted_or_sent_without_consent(client, monkeypatch):
    posted = []
    monkeypatch.setattr(telemetry, "_post", posted.append)
    assert client.get("/api/settings").json()["telemetry"] is None  # Standard: aus, bis sie zustimmt
    client.post("/api/events", json={"name": "view_opened", "props": {"bereich": "chat"}})
    assert stored(client) == [] and client.app.state.sender.send_pending() == 0 and posted == []

    client.put("/api/settings", json={"telemetry": True})
    client.post("/api/events", json={"name": "view_opened", "props": {"bereich": "chat"}})
    client.put("/api/settings", json={"telemetry": False})  # abgeschaltet: Ungesendetes wird gelöscht
    assert stored(client) == [] and client.app.state.sender.send_pending() == 0 and posted == []


@pytest.mark.usefixtures("telemetry_on")
def test_sent_only_after_posthog_confirms(client, monkeypatch):
    client.post("/api/events", json={"name": "answer_rated", "props": {"bewertung": "down", "grund": "zu_langsam"}})

    def offline(batch):
        raise ConnectionError("kein Netz")

    monkeypatch.setattr(telemetry, "_post", offline)  # nicht die Netzsperre auslösen: die ließe schon DNS-Anfragen durch
    assert client.app.state.sender.send_pending() == 0  # kein Netz: still, beim nächsten Mal erneut
    assert not any(e["sent"] for e in stored(client))

    batches = []
    monkeypatch.setattr(telemetry, "_post", batches.append)
    assert client.app.state.sender.send_pending() == len(stored(client)) > 0
    assert all(e["sent"] for e in stored(client)) and client.app.state.sender.send_pending() == 0
    rated = next(m for m in batches[0] if m["event"] == "answer_rated")
    install = client.get("/api/settings").json()["install_id"]
    assert rated["distinct_id"] == install and len(install) == 36
    assert rated["properties"] == {"bewertung": "down", "grund": "zu_langsam", "sitzung": client.app.state.track.session, "$geoip_disable": True}
    assert rated["uuid"] and rated["timestamp"].endswith("+00:00")
