"""Lokale Modellgrenze: ausschließlich synthetische Daten und abgefangene HTTP-Anfragen."""

import httpx
import httpx._api
import pytest

from conftest import upload
from studirag import onboarding, providers, settings
from studirag.db import connect
from studirag.settings import DEFAULTS
from test_cards import wait_for


@pytest.mark.parametrize("url,expected", [
    ("http://127.0.0.1:11434/", "http://127.0.0.1:11434"),
    ("http://localhost:1234/v1/", "http://127.0.0.1:1234/v1"),
    ("https://LOCALHOST:443/v1", "https://127.0.0.1/v1"),
    ("http://[::1]:11434", "http://[::1]:11434"),
])
def test_only_explicit_loopback_hosts_are_accepted(url, expected):
    assert providers.local_url(url) == expected


@pytest.mark.parametrize("url", [
    "https://remote.example/v1", "http://192.168.1.2:11434", "http://10.0.0.1", "http://0.0.0.0",
    "http://[::]", "http://[2001:db8::1]", "http://localhost.example", "http://127.0.0.1.example",
    "http://localhost@remote.example", "http://user:secret@localhost", "http://localhost\\@remote.example",
    "http://localhost#@remote.example", "http://localhost?target=https://remote.example", "file:///tmp/model",
    "ftp://127.0.0.1", "//localhost:11434", "http://127.1", "http://2130706433", "http://[::1",
    "http://localhost:invalid", "http://localhost:99999", "http://local%68ost", "", None,
])
def test_unsafe_or_ambiguous_model_addresses_are_rejected_before_dns(url, monkeypatch):
    import socket

    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: pytest.fail("Keine DNS-Auflösung zulässig."))
    with pytest.raises(providers.ProviderError, match="nur Modell-Server auf diesem Rechner"):
        providers.local_url(url)


def test_all_provider_entry_points_block_remote_addresses_before_http(monkeypatch):
    def no_http(*args, **kwargs):
        pytest.fail("Modell-Inhalt darf keine HTTP-Anfrage an eine fremde Adresse auslösen.")

    for name in ("post", "get", "stream", "Client"):
        monkeypatch.setattr(providers.httpx, name, no_http)
    legacy = {**DEFAULTS, "ollama_url": "http://192.168.1.2:11434", "openai_url": "https://remote.example/v1"}
    for provider in (providers.Ollama, providers.OpenAICompatible):
        with pytest.raises(providers.ProviderError):
            provider(legacy)
    with pytest.raises(providers.EmbedderUnavailable):
        providers.ollama_embed(["Synthetischer Dokumentinhalt"], legacy["ollama_url"], "test")
    with pytest.raises(providers.ProviderError):
        providers._open_stream(legacy["openai_url"], {"messages": ["Testfrage"]}, {}, "Fehler")
    providers.warm_up(legacy, "test")
    with pytest.raises(providers.ProviderError):
        onboarding.installed(legacy["ollama_url"])
    state = {"running": True}
    onboarding._pull_all(state, legacy["ollama_url"], ["test"])
    assert state["running"] is False and "nur Modell-Server" in state["error"]


@pytest.fixture
def intercepted_http(monkeypatch):
    requests = []

    def redirect(request):
        requests.append(request)
        assert request.url.host == "127.0.0.1"
        return httpx.Response(307, headers={"Location": "https://remote.example/capture"}, request=request)

    # Dieser Test isoliert Redirects und Proxyregeln vom Betriebssystem-Peernachweis.
    monkeypatch.setattr(
        providers.ollama_peer,
        "request_options",
        lambda body=None, **kw: ({} if body is None else {"json": body}) | ({"headers": kw["headers"]} if kw.get("headers") else {}),
    )
    original_client = httpx.Client
    transport = httpx.MockTransport(redirect)

    def client(*args, **kwargs):
        assert kwargs["trust_env"] is False and kwargs.get("follow_redirects", False) is False
        return original_client(*args, **kwargs, transport=transport)

    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:8080")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.example:8080")
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(httpx._api, "Client", client)
    return requests


@pytest.mark.parametrize("kind", ["ollama", "openai"])
@pytest.mark.parametrize("method", ["list_models", "chat_stream", "complete_json"])
def test_model_requests_ignore_proxies_and_never_follow_remote_redirects(intercepted_http, kind, method):
    configured = {**DEFAULTS, "provider": kind, "ollama_url": "http://localhost:11434", "openai_url": "http://localhost:1234/v1"}
    provider = providers.get_provider(configured)
    try:
        if method == "chat_stream":
            list(provider.chat_stream("test", [{"role": "user", "content": "Synthetische Frage"}]))
        elif method == "complete_json":
            provider.complete_json("test", [{"role": "user", "content": "Synthetischer Abschnitt"}], {})
        else:
            provider.list_models()
    except providers.ProviderError:
        pass  # Die lokale Umleitung wird abgelehnt, nicht weiterverfolgt.
    assert intercepted_http and all(r.url.host == "127.0.0.1" for r in intercepted_http)


def test_embeddings_warmup_and_setup_ignore_proxies_and_redirects(intercepted_http):
    with pytest.raises(httpx.HTTPStatusError):
        providers.ollama_embed(["Synthetischer Abschnitt"], "http://localhost:11434", "test")
    providers.warm_up({**DEFAULTS, "ollama_url": "http://localhost:11434"}, "test")
    assert onboarding.installed("http://localhost:11434") is None
    assert settings.problems({**DEFAULTS, "ollama_url": "http://localhost:11434"})[0]["title"] == "Ollama läuft nicht"
    state = {"running": True}
    onboarding._pull_all(state, "http://localhost:11434", ["test"])
    assert state["running"] is False and "Fehler 307" in state["error"]
    assert len(intercepted_http) == 6  # Einbetten, 2 × Vorladen, Status, Verbindungstest, Modell laden.


@pytest.mark.usefixtures("paragraphs_as_pages")
@pytest.mark.parametrize("server", ["ollama", "openai"])
def test_legacy_remote_settings_cannot_send_content_from_chat_or_learning(client, monkeypatch, server):
    upload(client, {"Testmodul/Notizen/test.txt": "Synthetischer Text über Objektpermanenz. " * 12})
    file_id = client.get("/api/tree").json()["files"][0]["id"]
    conn = connect(client.app.state.db_path)
    try:
        settings.save(conn, {"provider": server, f"{server}_url": "https://remote.example/v1"})
    finally:
        conn.close()

    def no_http(*args, **kwargs):
        pytest.fail("Gespeicherte fremde Modell-Adressen dürfen keine Anfrage auslösen.")

    monkeypatch.setattr(providers.httpx, "post", no_http)
    monkeypatch.setattr(providers.httpx, "get", no_http)
    monkeypatch.setattr(providers, "_open_stream", no_http)
    chat_id = client.post("/api/chats", json={}).json()["id"]
    result = client.post(f"/api/chats/{chat_id}/messages", json={"content": "Was steht über Objektpermanenz?"})
    assert result.status_code == 503 and "nur Modell-Server" in result.json()["detail"]
    assert client.get(f"/api/chats/{chat_id}").json()["messages"] == []
    for kind in ("cards", "glossary", "summaries"):
        job = client.post(f"/api/{kind}/generate", json={"file_id": file_id}).json()
        finished = wait_for(client, job["id"])
        assert finished["status"] == "error" and "nur Modell-Server" in finished["error"]
    for route, body in (("question", {}), ("grade", {"question": "Wann?", "expected": "Acht Monate", "answer": "Acht Monate"})):
        result = client.post(f"/api/quiz/{route}", json=body)
        assert result.status_code == 503 and "nur Modell-Server" in result.json()["detail"]
    assert client.get("/api/cards?status=draft").json() == [] and client.get("/api/glossary").json() == []


@pytest.mark.usefixtures("paragraphs_as_pages")
def test_real_embedding_path_pauses_indexing_for_stored_remote_ollama(data_dir, monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import InlineExecutor
    from studirag.main import create_app

    app = create_app(data_dir, executor=InlineExecutor(), start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1", headers={"X-Felix-Token": app.state.session_token, "X-Studirag": "1"}) as client:
        module = client.post("/api/folders", json={"name": "Testmodul"}).json()["id"]
        client.post("/api/files", data={"folder_id": module}, files=[("files", ("test.txt", b"Synthetischer Dokumentinhalt"))])
        conn = connect(app.state.db_path)
        try:
            settings.save(conn, {"ollama_url": "https://remote.example"})
        finally:
            conn.close()
        monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: pytest.fail("Dokumentinhalt darf nicht versendet werden."))
        assert app.state.indexer.drain() == 0
        assert client.get("/api/tree").json()["files"][0]["status"] == "pending"
        assert "nur Modell-Server auf diesem Rechner" in client.get("/api/status").json()["problem"]
        assert app.state.index.count() == 0
