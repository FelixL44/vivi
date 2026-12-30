"""Einstellungen, Verbindungstest, Wechsel des Embedding-Modells; dazu echte Ollama-Tests, falls Ollama läuft."""

import pytest

from conftest import upload
from studirag import settings
from studirag.db import connect
from studirag.providers import Ollama
from studirag.search import Index
from studirag.settings import DEFAULTS


def test_defaults_and_secret_key(client):
    s = client.get("/api/settings").json()
    assert {k: s[k] for k in ("provider", "ollama_url", "embed_model", "temperature", "num_ctx")} == {
        "provider": "ollama",
        "ollama_url": "http://127.0.0.1:11434",
        "embed_model": "bge-m3",
        "temperature": 0.4,
        "num_ctx": 8192,
    }
    assert s["remote_warning"] is None and s["data_dir"].endswith("StudiRAG")
    assert s["theme"] == "light" and client.put("/api/settings", json={"theme": "dark"}).json()["theme"] == "dark"
    assert s["sound"] == "retro" and client.put("/api/settings", json={"sound": "off"}).json()["sound"] == "off"
    assert s["user_name"] == "" and s["onboarded"] is False  # Vivi begrüßt beim ersten Start
    assert s["tour_version"] == 0 and client.put("/api/settings", json={"tour_version": 2}).json()["tour_version"] == 2  # „Neu in Vivi“ gesehen
    assert s["hints_seen"] is None  # wer schon eingerichtet ist, bekommt keine Tipps
    assert client.put("/api/settings", json={"hints_seen": ["suche"]}).json()["hints_seen"] == ["suche"]

    client.put("/api/settings", json={"openai_api_key": "geheim-123"})
    s = client.get("/api/settings").json()
    assert "openai_api_key" not in s and s["openai_api_key_set"] is True


@pytest.mark.parametrize("bad", [{"temperature": 3}, {"num_ctx": 100}, {"provider": "foo"}, {"ollama_url": "ftp://x"}, {"theme": "pink"}, {"sound": "laut"}, {"user_name": "x" * 41}])
def test_invalid_values_are_rejected(client, bad):
    assert client.put("/api/settings", json=bad).status_code == 422


@pytest.mark.parametrize("field,url", [
    ("openai_url", "https://api.beispiel.eu/v1"),
    ("ollama_url", "http://192.168.1.20:11434"),
    ("ollama_url", "http://localhost.example:11434"),
])
def test_remote_addresses_are_rejected_without_saving_other_settings(client, field, url):
    before = client.get("/api/settings").json()
    r = client.put("/api/settings", json={field: url, "theme": "dark"})
    assert r.status_code == 400 and "nur Modell-Server auf diesem Rechner" in r.json()["detail"]
    assert client.get("/api/settings").json() == before


def test_local_servers_are_allowed_and_localhost_is_pinned(client):
    s = client.put("/api/settings", json={"provider": "openai", "openai_url": "http://127.0.0.1:1234/v1"}).json()
    assert s["remote_warning"] is None  # LM Studio auf demselben Rechner
    s = client.put("/api/settings", json={"ollama_url": "http://localhost:11434/"}).json()
    assert s["ollama_url"] == "http://127.0.0.1:11434" and s["remote_warning"] is None


def test_stored_remote_addresses_stay_visible_but_cannot_be_used(client, monkeypatch):
    conn = connect(client.app.state.db_path)
    try:
        settings.save(conn, {"provider": "openai", "openai_url": "https://old.example/v1", "ollama_url": "http://192.168.1.20:11434"})
    finally:
        conn.close()
    current = client.get("/api/settings").json()
    assert current["openai_url"] == "https://old.example/v1" and "blockiert" in current["remote_warning"]

    def no_request(*args, **kwargs):
        pytest.fail("Blockierte Adressen dürfen nicht einmal abgefragt werden.")

    monkeypatch.setattr(settings.httpx, "get", no_request)
    monkeypatch.setattr(settings.httpx, "post", no_request)
    assert client.get("/api/models").status_code == 503
    assert client.get("/api/setup").status_code == 503
    assert client.post("/api/setup/pull").status_code == 503
    assert client.post("/api/settings/check").json()["problems"][0]["title"] == "Modell-Adresse blockiert"
    assert client.put("/api/settings", json={"telemetry": False}).status_code == 200
    fixed = client.put("/api/settings", json={"provider": "ollama", "ollama_url": "http://127.0.0.1:11434"}).json()
    assert fixed["remote_warning"] is None
    assert client.put("/api/settings", json={"provider": "openai"}).status_code == 400


def test_switching_to_a_stored_remote_ollama_is_rejected(client):
    conn = connect(client.app.state.db_path)
    try:
        settings.save(conn, {"provider": "openai", "openai_url": "http://127.0.0.1:1234/v1", "ollama_url": "https://old.example"})
    finally:
        conn.close()
    assert client.put("/api/settings", json={"provider": "ollama"}).status_code == 400
    assert client.get("/api/settings").json()["provider"] == "openai"


def test_new_embedding_model_needs_confirmation_and_reindexes(client, paragraphs_as_pages):
    upload(client, {"Statistik/a.txt": "Cohens d"})
    index = client.app.state.index
    assert index.count() == 1

    r = client.put("/api/settings", json={"embed_model": "nomic-embed-text"})
    assert r.status_code == 409 and "neu indexiert" in r.json()["detail"]
    assert client.get("/api/settings").json()["embed_model"] == "bge-m3"

    client.put("/api/settings", json={"embed_model": "nomic-embed-text", "confirm_reindex": True})
    assert index.count() == 0
    assert {f["status"] for f in client.get("/api/tree").json()["files"]} == {"pending"}
    client.app.state.indexer.drain()
    assert index.count() == 1


def test_vectors_from_before_a_reset_are_discarded(tmp_path):
    index = Index(tmp_path / "index")
    generation = index.generation
    index.reset()  # z. B. Modellwechsel, während eine Datei noch eingebettet wurde
    assert index.replace(1, [{"page": 1, "heading": "", "text": "x"}], [[0.1, 0.2]], generation) is False
    assert index.count() == 0


def test_check_explains_how_to_start_ollama(client):
    client.put("/api/settings", json={"ollama_url": "http://127.0.0.1:9"})  # hier läuft nichts
    problems = client.post("/api/settings/check").json()["problems"]
    assert problems[0]["title"] == "Ollama läuft nicht" and "ollama.com" in problems[0]["help"]


def test_check_covers_the_models_of_single_modules(client, monkeypatch):
    """„Alles bereit“ stimmt erst, wenn auch das eigene Modell eines Moduls da ist."""
    class Tags:
        def json(self):
            return {"models": [{"name": n} for n in ("bge-m3:latest", "da:1b")]}

    monkeypatch.setattr(settings.httpx, "get", lambda *a, **kw: Tags())
    monkeypatch.setattr(settings.Ollama, "thinks", lambda self, model: False)
    client.put("/api/settings", json={"chat_model": "da:1b", "cards_model": "da:1b"})
    module = client.post("/api/folders", json={"name": "Statistik"}).json()["id"]
    check = lambda: client.post("/api/settings/check").json()["problems"]  # noqa: E731
    assert check() == []
    client.patch(f"/api/folders/{module}", json={"chat_model": "weg:1b"})
    assert [p["title"] for p in check()] == ["Das Modell für „Statistik“ fehlt (weg:1b)"]
    client.patch(f"/api/folders/{module}", json={"chat_model": "da:1b"})
    client.app.state.indexer.problem = "Die Lesemodelle fehlen."  # oben steht der Hinweis, also nicht „Alles bereit“
    assert [p["help"] for p in check()] == ["Die Lesemodelle fehlen."]


def test_fine_tuned_models_get_a_name_and_no_pull_hint(client):
    """Fachmodelle heißen in der Oberfläche „Jura-Modell“; fehlen sie, hilft „ollama pull“ nicht (es gibt sie nur lokal)."""
    from studirag.providers import ProviderError, not_installed
    from studirag.telemetry import error_code

    assert client.get("/api/settings").json()["model_labels"]["felix-jura:7b"] == "Jura-Modell"
    assert settings.label(settings.RECOMMENDED_CHAT_MODEL) == "Vivi" and settings.label("llama3.1:8b") == "llama3.1:8b"
    hint = settings._missing("felix-jura:7b", "Das Chat-Modell")
    assert hint["title"] == "Das Chat-Modell „Jura-Modell“ fehlt" and "ollama pull" not in hint["help"]
    assert "ollama pull qwen2.5:7b" in settings._missing("qwen2.5:7b", "Das Chat-Modell")["help"]
    assert "ollama pull" not in not_installed("felix-jura:7b")
    assert error_code(ProviderError(not_installed("felix-jura:7b"))) == "modell_fehlt"


def _installed_chat_model():
    try:
        models = Ollama(DEFAULTS).list_models()
    except Exception:
        return None
    return DEFAULTS["chat_model"] if DEFAULTS["chat_model"] in models else (models or [None])[0]


CHAT_MODEL = _installed_chat_model()
needs_ollama = pytest.mark.skipif(CHAT_MODEL is None, reason="Ollama läuft nicht oder hat kein Chat-Modell")


@pytest.mark.slow
@needs_ollama
def test_real_ollama_streams_and_hides_embedding_models():
    ollama = Ollama(DEFAULTS)
    assert not any("bge-m3" in m for m in ollama.list_models())
    text = "".join(ollama.chat_stream(CHAT_MODEL, [{"role": "user", "content": "Antworte nur mit dem Wort: Hallo"}]))
    assert "hallo" in text.lower()


@pytest.mark.slow
@needs_ollama
def test_real_ollama_reports_missing_model():
    from studirag.providers import ProviderError

    with pytest.raises(ProviderError, match="ollama pull gibtsnicht"):
        Ollama(DEFAULTS).chat_stream("gibtsnicht:1b", [{"role": "user", "content": "x"}])



def test_thinking_models_answer_without_thinking(monkeypatch):
    """Denkmodelle (qwen3.5 & Co.) laufen mit think=false; liefert Ollama trotzdem ein „thinking“, wird es verworfen."""
    from studirag import providers

    sent = {}

    class Response:
        status_code = 200

        def iter_lines(self):
            yield '{"message": {"role": "assistant", "content": "", "thinking": "Okay, let me check the sources"}}'
            yield '{"message": {"role": "assistant", "content": "Ab acht Monaten [1]."}}'
            yield '{"done": true}'

        def close(self):
            pass

    def fake_open(url, body, headers, unreachable, abort):
        sent.update(body)
        return Response(), Response()

    monkeypatch.setattr(providers, "_open_stream", fake_open)
    monkeypatch.setattr(providers.Ollama, "thinks", lambda self, model: True)
    text = "".join(Ollama(DEFAULTS).chat_stream("qwen3:4b", [{"role": "user", "content": "?"}]))
    assert sent["think"] is False and text == "Ab acht Monaten [1]."


# Den Provider „openai“ gegen Ollamas /v1 zu testen geht seit der Sicherheitsprüfung (21.11.2026) nicht mehr: er lehnt
# Ollamas Port ab (test_session_security). Sein Streaming und JSON prüft test_providers mit einem nachgebauten Server.
@pytest.mark.slow
@needs_ollama
def test_real_models_answer_in_the_card_schema():
    from studirag.cards import SCHEMA

    provider = Ollama(DEFAULTS)
    messages = [
        {"role": "system", "content": "Erstelle genau 1 Karteikarte aus dem Abschnitt."},
        {"role": "user", "content": "[1] Skript.pdf, S. 2\nObjektpermanenz entwickelt sich ab etwa acht Monaten."},
    ]
    card = provider.complete_json(CHAT_MODEL, messages, SCHEMA)["karten"][0]
    assert card["frage"] and card["antwort"] and card["abschnitt"] == 1


def test_problem_report_shows_system_and_log_with_home_shortened(client, tmp_path, monkeypatch):
    """FEL-126: Text zum Weitergeben; Vivi verschickt nichts, der Benutzerordner wird zu „~“."""
    from pathlib import Path

    log = tmp_path / "Vivi.log"
    log.write_text("erste\n" + f"Fehler beim Einlesen von {Path.home()}/StudiRAG/Modul/skript.pdf\n", encoding="utf8")
    monkeypatch.setattr(settings, "LOG", log)
    text = client.get("/api/report").json()["text"]
    assert text.startswith("Vivi ") and "Modelle: Chat" in text and "\nerste\n" in text
    assert "~/StudiRAG/Modul/skript.pdf" in text and str(Path.home()) not in text
    monkeypatch.setattr(settings, "LOG", tmp_path / "fehlt.log")
    assert "(kein Protokoll gefunden)" in client.get("/api/report").json()["text"]
    assert isinstance(client.get("/api/settings").json()["slow_machine"], bool)
