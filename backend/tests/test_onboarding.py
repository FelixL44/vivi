"""Einrichtung in der App: Ollama-Status, fehlende Modelle, Laden mit Fortschritt (gegen ein nachgebautes Ollama)."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class FakeOllama(BaseHTTPRequestHandler):
    models = ["bge-m3:latest"]
    broken = set()  # Modelle, deren Laden scheitert

    def do_GET(self):
        self._send([json.dumps({"models": [{"name": m} for m in self.models]})])

    def do_POST(self):
        model = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"]
        if model in self.broken:
            return self._send([json.dumps({"status": "pulling manifest"}), json.dumps({"error": "file does not exist"})])
        steps = [{"status": "pulling manifest"}, {"status": "pulling abc", "total": 100, "completed": 40}, {"status": "success"}]
        self.models.append(model)
        self._send([json.dumps(s) for s in steps])

    def _send(self, lines):
        body = "\n".join(lines).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def ollama():
    FakeOllama.models, FakeOllama.broken = ["bge-m3:latest"], set()
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def wait_for_pull(client):
    for _ in range(100):
        setup = client.get("/api/setup").json()
        if not setup["pull"]["running"]:
            return setup
        time.sleep(0.05)
    raise AssertionError("Laden hängt")


def test_missing_ollama_is_reported(client):
    client.put("/api/settings", json={"ollama_url": "http://127.0.0.1:9"})  # hier läuft nichts
    setup = client.get("/api/setup").json()
    assert setup["ollama"] is False and not any(m["installed"] for m in setup["models"])
    assert client.post("/api/setup/pull").status_code == 400


def test_missing_models_are_pulled(client, ollama):
    client.put("/api/settings", json={"ollama_url": ollama, "chat_model": "qwen2.5:7b", "cards_model": "qwen2.5:7b"})
    setup = client.get("/api/setup").json()
    assert setup["ollama"] is True
    assert [(m["name"], m["role"], m["size"], m["installed"]) for m in setup["models"]] == [
        ("bge-m3", "Suchmodell", "1,2 GB", True),
        ("qwen2.5:7b", "Sprachmodell", "4,7 GB", False),  # Lernmodell ist dasselbe, nur einmal
    ]
    assert client.post("/api/setup/pull").json()["running"] is True
    setup = wait_for_pull(client)
    assert setup["pull"]["error"] is None and all(m["installed"] for m in setup["models"])


def test_pull_errors_are_shown(client, ollama):
    FakeOllama.broken = {"gibtsnicht:1b"}
    client.put("/api/settings", json={"ollama_url": ollama, "chat_model": "gibtsnicht:1b", "cards_model": ""})
    client.post("/api/setup/pull")
    assert wait_for_pull(client)["pull"]["error"] == "Ollama konnte „gibtsnicht:1b“ nicht laden: file does not exist"


def test_missing_models_load_without_a_click(client, ollama):
    """FEL-181: Auch wer in der Einrichtung „Später“ klickt, bekommt die Modelle, sobald Ollama läuft."""
    from studirag import onboarding

    client.put("/api/settings", json={"ollama_url": ollama, "chat_model": "qwen3.5:9b", "cards_model": "felix-jura:7b"})
    assert onboarding.check_and_pull(client.app) == ["qwen3.5:9b"]  # Fachmodelle gibt es nicht zum Herunterladen
    assert onboarding.check_and_pull(client.app) == []  # läuft schon
    assert client.get("/api/status").json()["pull"]["model"] in ("qwen3.5:9b", None)  # Fortschritt unten links
    assert wait_for_pull(client)["pull"]["error"] is None and "qwen3.5:9b" in FakeOllama.models
    assert onboarding.check_and_pull(client.app) == []  # nichts mehr zu tun


def test_the_own_model_of_a_module_loads_too(client, ollama):
    """FEL-286: Der Chat verspricht „lädt Vivi von selbst“, geladen wurden aber nur die allgemeinen Modelle."""
    from studirag import onboarding

    client.put("/api/settings", json={"ollama_url": ollama, "chat_model": "bge-m3", "cards_model": ""})
    for name, model in (("A", "selbstgebaut:1b"), ("B", "llama3.1:8b"), ("C", "felix-jura:7b"), ("D", "claude/sonnet"), ("E", "x:1b-cloud")):
        module = client.post("/api/folders", json={"name": name}).json()["id"]
        client.patch(f"/api/folders/{module}", json={"chat_model": model})
    FakeOllama.broken = {"selbstgebaut:1b"}
    assert onboarding.check_and_pull(client.app) == ["selbstgebaut:1b", "llama3.1:8b"]
    setup = wait_for_pull(client)
    assert "llama3.1:8b" in FakeOllama.models  # ein Fehler hält die übrigen nicht auf
    assert [(m["role"], m["installed"]) for m in setup["models"][1:]] == [("Modell für „A“", False), ("Modell für „B“", True)]
    problems = {p["title"]: p["help"] for p in client.post("/api/settings/check").json()["problems"]}
    assert "lädt es von selbst" in problems["Das Modell für „A“ fehlt (selbstgebaut:1b)"]
    assert "anderes Modell" in problems["Das Modell für „C“ fehlt (Jura-Modell)"]
    assert "file does not exist" in problems["Das Laden hat zuletzt nicht geklappt"]


def test_after_a_failed_pull_vivi_waits_before_retrying(client, ollama, monkeypatch):
    from studirag import onboarding

    FakeOllama.broken = {"gibtsnicht:1b"}
    client.put("/api/settings", json={"ollama_url": ollama, "chat_model": "gibtsnicht:1b", "cards_model": ""})
    assert onboarding.check_and_pull(client.app) == ["gibtsnicht:1b"]
    wait_for_pull(client)
    assert onboarding.check_and_pull(client.app) == []  # nicht alle 30 s von vorn (z. B. ohne Internet)
    now = time.time()
    monkeypatch.setattr(onboarding.time, "time", lambda: now + onboarding.RETRY_AFTER + 1)
    assert onboarding.check_and_pull(client.app) == ["gibtsnicht:1b"]
    wait_for_pull(client)


def test_without_ollama_nothing_is_pulled(client):
    from studirag import onboarding

    client.put("/api/settings", json={"ollama_url": "http://127.0.0.1:9"})  # hier läuft nichts
    assert onboarding.check_and_pull(client.app) == []
    assert client.get("/api/status").json()["pull"]["running"] is False
