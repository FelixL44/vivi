import sys
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from studirag import ollama_peer


def test_browser_session_protects_api_and_raw_files(client):
    with TestClient(client.app, base_url="http://127.0.0.1") as browser:
        for path in ("/api/status", "/api/files/1/raw"):
            assert browser.get(path).status_code == 401
        assert browser.post("/api/session", headers={"X-Studirag": "1"}).status_code == 401
        headers = {"X-Felix-Token": client.app.state.session_token, "X-Studirag": "1"}
        response = browser.post("/api/session", headers=headers)
        assert response.status_code == 200
        prefix = "/api/" + response.json()["scope"]
        assert browser.get(prefix + "/status").status_code == 200
        assert browser.get("/api/status").status_code == 401
        browser.cookies.clear()
        assert browser.get(prefix + "/status").status_code == 401


def test_launch_code_works_once_and_expires(client, monkeypatch):
    from studirag import main

    with TestClient(client.app, base_url="http://127.0.0.1") as browser:
        code = client.app.state.issue_launch()
        launch = {"X-Felix-Launch": code, "X-Studirag": "1"}
        response = browser.post("/api/session", headers=launch)
        assert response.status_code == 200
        assert browser.get("/api/" + response.json()["scope"] + "/status").status_code == 200
        assert browser.post("/api/session", headers=launch).status_code == 401  # schon eingelöst
        assert browser.post("/api/launch", headers={"X-Studirag": "1"}).status_code == 401  # nur mit Sitzungs-Token
        second = client.post("/api/launch").json()["code"]  # client trägt das Sitzungs-Token (conftest)
        assert second != code
        monkeypatch.setattr(main.time, "monotonic", lambda: float("inf"))  # abgelaufen
        assert browser.post("/api/session", headers={"X-Felix-Launch": second, "X-Studirag": "1"}).status_code == 401


def test_document_body_requires_verified_socket(monkeypatch):
    class Stream:
        def get_extra_info(self, name):
            return ("127.0.0.1", 50000 if name == "client_addr" else 11434)

    def opts():
        return ollama_peer.request_options({"input": ["Nur Testdaten"]})

    with pytest.raises(httpx.ConnectError):
        list(opts()["content"])
    for accepted in [False, True]:
        def owns(local, remote):
            assert local == ("127.0.0.1", 50000) and remote == ("127.0.0.1", 11434)
            return accepted
        monkeypatch.setattr(ollama_peer, "owns_connection", owns)
        req = opts()
        trace = req["extensions"]["trace"]
        if accepted:
            trace("connection.connect_tcp.complete", {"return_value": Stream()})
            assert b"Nur Testdaten" in b"".join(req["content"])
        else:
            with pytest.raises(httpx.ConnectError):
                trace("connection.connect_tcp.complete", {"return_value": Stream()})
            with pytest.raises(httpx.ConnectError):
                list(req["content"])


def test_session_file_is_removed_on_shutdown(data_dir):
    from conftest import InlineExecutor, fake_embed
    from studirag import main, session

    app = main.create_app(data_dir, embed=fake_embed, executor=InlineExecutor(), start_worker=False)
    path = session.session_file(data_dir, main.PORT)
    with TestClient(app, base_url="http://127.0.0.1"):
        assert path.read_text() == app.state.session_token
    assert not path.exists()  # ein alter Token kann beim nächsten Start nichts mehr beweisen


def test_token_only_goes_to_a_listener_that_proves_it(tmp_path, monkeypatch):
    from studirag import session

    path = session.session_file(tmp_path, 8765)
    path.parent.mkdir()
    path.write_text("t" * 64)
    asked = []

    def fake_get(url, **kwargs):
        asked.append(url)
        challenge = url.rsplit("/", 1)[1]
        return Mock(json=lambda: answer(challenge))

    monkeypatch.setattr(session.httpx, "get", fake_get)
    answer = lambda challenge: "falsch"  # Hochstapler kennt den Token nicht
    assert session.running_token("http://127.0.0.1:8765", tmp_path, 8765) is None
    answer = lambda challenge: session.proof("t" * 64, challenge)  # echte Instanz
    assert session.running_token("http://127.0.0.1:8765", tmp_path, 8765) == "t" * 64
    assert all("t" * 64 not in url for url in asked)  # der Token selbst geht nie mit der Prüfung raus


def test_cloud_models_are_hidden_and_refused(monkeypatch):
    from studirag import providers
    from studirag.settings import DEFAULTS

    tags = {"models": [{"name": "qwen2.5:7b", "details": {"family": "qwen2"}},
                       {"name": "gpt-oss:120b-cloud", "details": {"family": "gptoss"}},
                       {"name": "andere:latest", "remote_host": "https://ollama.com:443", "details": {"family": "x"}}]}
    monkeypatch.setattr(providers.httpx, "get", lambda *a, **k: Mock(status_code=200, json=lambda: tags))
    ollama = providers.Ollama(DEFAULTS)
    assert ollama.list_models() == ["qwen2.5:7b"]

    sent = []
    monkeypatch.setattr(providers, "_ollama_post", lambda *a, **k: sent.append(a))
    for name, show in [("gpt-oss:120b-cloud", {}), ("tarnname", {"remote_model": "gpt-oss:120b", "remote_host": "https://ollama.com:443"})]:
        monkeypatch.setattr(providers.httpx, "post", lambda *a, show=show, **k: Mock(status_code=200, json=lambda: show))
        with pytest.raises(providers.ProviderError, match="Ollama-Cloud"):
            ollama.complete_json(name, [{"role": "user", "content": "Nur Testdaten"}], {})
    assert sent == []  # kein Inhalt verlässt Vivi
    with pytest.raises(providers.EmbedderUnavailable, match="Ollama-Cloud"):
        providers.ollama_embed(["Nur Testdaten"], "http://127.0.0.1:11434", "embed:cloud")


def test_openai_provider_cannot_reach_ollama_cloud_models(monkeypatch):
    from studirag import providers
    from studirag.settings import DEFAULTS

    with pytest.raises(providers.ProviderError, match="Ollama auf diesem Rechner"):  # Ollamas /v1 nur über den Ollama-Provider
        providers.OpenAICompatible({**DEFAULTS, "provider": "openai", "openai_url": "http://localhost:11434/v1"})
    server = providers.OpenAICompatible({**DEFAULTS, "provider": "openai", "openai_url": "http://127.0.0.1:1234/v1"})
    listing = {"data": [{"id": "lokal"}, {"id": "gpt-oss:120b-CLOUD"}]}
    monkeypatch.setattr(providers, "_openai_get", lambda *a, **k: Mock(status_code=200, json=lambda: listing))
    assert server.list_models() == ["lokal"]
    sent = []
    monkeypatch.setattr(providers, "_open_stream", lambda *a: sent.append(a))
    monkeypatch.setattr(providers, "_openai_post", lambda *a, **k: sent.append(a))
    with pytest.raises(providers.ProviderError, match="Ollama-Cloud"):
        server.chat_stream("kimi-k2:1t-cloud", [{"role": "user", "content": "Nur Testdaten"}])
    with pytest.raises(providers.ProviderError, match="Ollama-Cloud"):
        server.complete_json("kimi-k2:1t-cloud", [{"role": "user", "content": "Nur Testdaten"}], {})
    assert sent == []


def test_app_csp_disables_docs_and_limits_window_navigation(client):
    from studirag import main

    csp = client.get("/api/status").headers["content-security-policy"]
    for directive in ("default-src 'self'", "script-src 'self'", "connect-src 'self'", "object-src 'none'", "frame-ancestors 'self'"):
        assert directive in csp
    for doc_path in ("/docs", "/redoc", "/openapi.json"):
        r = client.get(doc_path)
        assert r.status_code == 404 or "jsdelivr" not in r.text and "openapi" not in r.headers.get("content-type", "")

    origin = "http://127.0.0.1:8765"
    for allowed in ("http://127.0.0.1:8765/#felix=abc", "http://127.0.0.1:8765/pdfjs/web/viewer.html", "about:blank", "blob:http://127.0.0.1:8765/x"):
        assert main._allowed_window_url(allowed, origin)
    for blocked in ("http://localhost:8765/", "http://localhost:9000/probe.html", "http://127.0.0.1:9999/", "https://evil.example/", "file:///etc/passwd", "x-apple.systempreferences:"):
        assert not main._allowed_window_url(blocked, origin)


def test_openai_provider_verifies_local_peer_before_sending_content_or_key(client, monkeypatch, paragraphs_as_pages):
    import http.server
    import json
    import threading

    from conftest import upload
    from studirag import memory

    received = []

    class Stub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(("GET", self.path, dict(self.headers), ""))
            body = b'{"data":[{"id":"lokal-m"}]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8", "replace")
            received.append(("POST", self.path, dict(self.headers), raw))
            payload = json.loads(raw)
            if payload.get("stream"):
                body = b'data: {"choices":[{"delta":{"content":"Antwort [1]"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
                kind = "text/event-stream"
            else:
                body = b'{"choices":[{"message":{"content":"{\\"operationen\\":[]}"},"finish_reason":"stop"}]}'
                kind = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        client.put("/api/settings", json={
            "provider": "openai", "openai_url": f"http://127.0.0.1:{port}/v1", "openai_api_key": "dummy-geheim",
            "chat_model": "lokal-m", "cards_model": "lokal-m",
        })
        upload(client, {"Modul/Notizen/geheim.md": "GEHEIMMARKER aus Unterlagen"})
        mem = client.post("/api/memories", json={"text": "NUR_LOKAL_FAKT"}).json()
        client.patch(f"/api/memories/{mem['id']}", json={"nur_lokal": True})

        # Fremdes Konto hält den Port (kein eigener Prozess besitzt die Verbindung): nichts darf ankommen
        real_iter = ollama_peer.psutil.process_iter
        monkeypatch.setattr(ollama_peer.psutil, "process_iter", lambda: [])
        assert client.get("/api/models").status_code == 503
        chat_id = client.post("/api/chats", json={}).json()["id"]
        r = client.post(f"/api/chats/{chat_id}/messages", json={"content": "Ich mag Beispiele. Was ist GEHEIMMARKER?"})
        assert '"type": "error"' in r.text
        from studirag.db import connect

        conn = connect(client.app.state.db_path)
        try:
            with conn:
                conn.execute("INSERT INTO messages (chat_id, role, content) VALUES (?, 'user', 'Ich studiere Psychologie.')", (chat_id,))
        finally:
            conn.close()
        assert memory.run_extraction(client.app, chat_id) == []
        assert received == []

        # Eigener Prozess hält den Port: Verbindung wird bestätigt und funktioniert
        monkeypatch.setattr(ollama_peer.psutil, "process_iter", real_iter)
        assert client.get("/api/models").json() == ["lokal-m"]
        r_ok = client.post(f"/api/chats/{chat_id}/messages", json={"content": "Was ist GEHEIMMARKER?"})
        assert "Antwort [1]" in r_ok.text
    finally:
        srv.shutdown()


def test_browser_mode_uses_ephemeral_port_and_discovers_running_instance(tmp_path, monkeypatch):
    from studirag import main, session

    monkeypatch.delenv("STUDIRAG_PORT", raising=False)
    assert main._bind_port(window=False) == 0
    assert main._bind_port(window=True) == 8765
    monkeypatch.setenv("STUDIRAG_PORT", "9876")
    assert main._bind_port(window=False) == 9876

    path = session.session_file(tmp_path, 54321)
    path.parent.mkdir()
    path.write_text("s" * 64)
    monkeypatch.delenv("STUDIRAG_PORT", raising=False)
    monkeypatch.setattr(session.httpx, "get", lambda url, **kw: Mock(json=lambda: session.proof("s" * 64, url.rsplit("/", 1)[1])))
    assert session.running_instance(tmp_path) == ("http://127.0.0.1:54321", "s" * 64)


def test_windows_listener_sets_exclusive_addr_use_without_reuseaddr(monkeypatch):
    import socket

    from studirag import main

    opts = []
    real_socket = socket.socket

    class RecordingSocket:
        def __init__(self, *a, **kw):
            self._sock = real_socket(*a, **kw)

        def setsockopt(self, level, optname, value):
            opts.append((level, optname, value))

        def __getattr__(self, name):
            return getattr(self._sock, name)

    monkeypatch.setattr(main.os, "name", "nt")
    monkeypatch.setattr(main.socket, "socket", RecordingSocket)
    sock = main._bind_listener("127.0.0.1", 0)
    try:
        excl = getattr(socket, "SO_EXCLUSIVEADDRUSE", -5)
        assert (socket.SOL_SOCKET, excl, 1) in opts
        assert not any(opt == socket.SO_REUSEADDR for _, opt, _ in opts)
    finally:
        sock.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="pywebview/Cocoa nur auf dem Mac")
def test_script_popup_opens_system_browser(monkeypatch):
    """window.open aus einem Skript (Moodle, Internet-Quellen) ist kein Klick: pywebview allein öffnete nichts."""
    from studirag import main
    from webview.platforms import cocoa

    cls, opened = cocoa.BrowserView.BrowserDelegate, []
    monkeypatch.setattr(main, "_WINDOW_GUARDED", False)
    monkeypatch.setattr(main.webbrowser, "open", lambda url, *a: opened.append(url))
    main._restrict_window_navigation("http://127.0.0.1:8765")

    class Action:
        def __init__(self, url):
            self.url = url

        def request(self):
            return SimpleNamespace(URL=lambda: self.url)

        def navigationType(self):
            return -1  # „sonstiges“, nicht angeklickt

    create = cls.webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_.callable
    for url in ("https://moodle.example/launch.php", "file:///etc/passwd"):
        create(None, None, None, Action(url), None)
    assert opened == ["https://moodle.example/launch.php"]
