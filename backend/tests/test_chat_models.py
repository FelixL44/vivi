"""Modellwahl im Chat (FEL-171): lokale Modelle immer, Cloud-Modelle nur mit Freigabe im Bereich, 409-Vertrauensgrenze."""

import json

import pytest

from conftest import folder, upload
from studirag import chat, exa, providers
from test_chat import FakeModel, ask, new_chat


pytestmark = pytest.mark.usefixtures("paragraphs_as_pages")


class FakeClaude:
    """Ersetzt ClaudeCLI in CLOUD_PROVIDERS für schnelle API-Tests ohne Subprozess."""

    def __init__(self):
        self.logged_in = True
        self.calls: list[tuple[str, list[dict]]] = []
        self.reply = ["Verantwortungsdiffusion ", "steigt mit der Gruppengröße [1]."]

    def __call__(self, settings=None):
        return self

    def list_models(self) -> list[str]:
        return ["claude/opus", "claude/sonnet", "claude/haiku"] if self.logged_in else []

    def chat_stream(self, model: str, messages: list[dict]):
        self.calls.append((model, messages))
        return iter(self.reply)


@pytest.fixture
def env(client, monkeypatch):
    local = FakeModel()
    local.list_models = lambda: ["llama3.2:3b", "qwen2.5:7b"]
    claude = FakeClaude()
    monkeypatch.setattr(chat, "get_provider", local)
    monkeypatch.setitem(providers.CLOUD_PROVIDERS, "anthropic", claude)
    for anbieter in ("google", "openai"):  # Gemini/ChatGPT: nicht angemeldet, ohne echte CLI
        other = FakeClaude()
        other.logged_in = False
        monkeypatch.setitem(providers.CLOUD_PROVIDERS, anbieter, other)
    upload(
        client,
        {
            "Sozialpsychologie/Notizen/bystander.txt": "Darley und Latané beschreiben Verantwortungsdiffusion",
            "Sozialpsychologie/Paper/Studie/milgram.txt": "Milgram untersuchte Gehorsam gegenüber Autoritäten",
            "Sozialpsychologie/Klausuren/altklausur.txt": "Geheime Altklausur zu Verantwortungsdiffusion und Milgram",
            "Entwicklungspsychologie/Skript/piaget.txt": "Objektpermanenz entsteht ab etwa acht Monaten",
        },
    )
    client.put("/api/settings", json={"chat_model": "qwen2.5:7b"})
    return client, local, claude


def share(c, name: str, anbieter: list[str] | None):
    r = c.patch(f"/api/folders/{folder(c, name)}", json={"freigabe": anbieter})
    assert r.status_code == 200, r.text


def send_msg(c, chat_id: int, content: str, model: str | None = None):
    body = {"content": content, **({"model": model} if model is not None else {})}
    return c.post(f"/api/chats/{chat_id}/messages", json=body)


def test_chat_models_always_list_claude_but_allow_it_only_when_logged_in_and_shared(env):
    """FEL-185: Claude ist im Chat immer wählbar; freigegeben wird dort. Erlaubt erst mit Anmeldung und Freigabe."""
    c, _, claude = env
    soz = folder(c, "Sozialpsychologie")
    entw = folder(c, "Entwicklungspsychologie")
    cloud = lambda fid: {m["model"]: m for m in c.get(f"/api/chat/models?folder_id={fid}").json() if m["anbieter"]}  # noqa: E731

    models = c.get(f"/api/chat/models?folder_id={soz}").json()
    assert [m["model"] for m in models if m["anbieter"] is None] == ["llama3.2:3b", "qwen2.5:7b"]
    assert next(m for m in models if m["default"])["model"] == "qwen2.5:7b"
    assert set(cloud(soz)) == {"claude/opus", "claude/sonnet", "claude/haiku", "gemini/pro", "gemini/flash", "chatgpt/standard"}
    assert all(m["connected"] == m["model"].startswith("claude/") and not m["allowed"] and m["coverage"] is None for m in cloud(soz).values())

    share(c, "Sozialpsychologie", ["anthropic"])
    sonnet = cloud(soz)["claude/sonnet"]
    assert sonnet["allowed"] and sonnet["label"] == "Claude Sonnet" and sonnet["anbieter"] == "anthropic"
    assert sonnet["coverage"]["partial"] is False and sonnet["coverage"]["hint"] is None
    assert not any(m["allowed"] for m in cloud(entw).values())  # Nachbarmodul bleibt gesperrt

    claude.logged_in = False  # CLI abgemeldet: sichtbar, aber nicht erlaubt
    assert all(not m["connected"] and not m["allowed"] for m in cloud(soz).values())


def test_connections_report_clis_and_keys_without_revealing_them(client, monkeypatch):
    from studirag import providers
    from studirag import settings as settings_mod

    class Cli:
        exe, label, exe_name, logged_in = "/usr/local/bin/claude", "Claude", "claude", (lambda self: True)

    class Missing:
        exe, label, exe_name, logged_in = None, "Gemini", "gemini", (lambda self: False)

    monkeypatch.setitem(settings_mod.CLI_LOGINS, "claude", Cli)
    monkeypatch.setitem(settings_mod.CLI_LOGINS, "gemini", Missing)
    monkeypatch.setitem(settings_mod.CLI_LOGINS, "chatgpt", Missing)
    client.put("/api/settings", json={"exa_api_key": "geheim-exa"})
    r = client.get("/api/connections").json()
    assert r == {"claude": {"installed": True, "logged_in": True}, "gemini": {"installed": False, "logged_in": False},
                 "chatgpt": {"installed": False, "logged_in": False}, "exa": True, "groq": False, "moodle": False}
    assert "geheim" not in json.dumps(r)
    r = client.post("/api/connections/gemini/login")  # nicht installiert: feste Meldung
    assert r.status_code == 400 and "Gemini ist noch nicht installiert" in r.json()["detail"]
    assert client.post("/api/connections/irgendwas/login").status_code == 404
    assert providers.CLOUD_PROVIDERS.keys() >= {"anthropic", "google", "openai"}


def test_partial_coverage_hints_for_folders_modules_and_notebooks(env):
    c, _, _ = env
    soz = folder(c, "Sozialpsychologie")
    klausuren = folder(c, "Klausuren")
    share(c, "Sozialpsychologie", ["anthropic"])
    share(c, "Klausuren", [])  # 2 von 3 Ordnern freigegeben (Notizen + Paper, Klausuren gesperrt)

    # Gesperrter Unterordner: kein Cloud-Modell wählbar
    assert not any(m["allowed"] for m in c.get(f"/api/chat/models?folder_id={klausuren}").json() if m["anbieter"])

    # Teilweise freigegebenes Modul: „Claude durchsucht 2 von 3 Ordnern“
    mod_models = c.get(f"/api/chat/models?folder_id={soz}").json()
    cov = next(m for m in mod_models if m["model"] == "claude/sonnet")["coverage"]
    assert cov == {"shared": 2, "total": 3, "unit": "Ordnern", "partial": True, "hint": "Claude durchsucht 2 von 3 Ordnern"}

    # Modulübergreifender Chat mit 7 Modulen, davon 3 freigegeben: „Claude durchsucht 3 von 7 Modulen“
    upload(c, {f"Modul{i}/Skript/datei.txt": f"Inhalt {i}" for i in range(3, 8)})
    share(c, "Entwicklungspsychologie", ["anthropic"])
    share(c, "Modul3", ["anthropic"])
    all_models = c.get("/api/chat/models").json()
    all_cov = next(m for m in all_models if m["model"] == "claude/opus")["coverage"]
    assert all_cov == {"shared": 3, "total": 7, "unit": "Modulen", "partial": True, "hint": "Claude durchsucht 3 von 7 Modulen"}

    # Notebook mit einer freigegebenen und einer gesperrten Datei
    files = {f["name"]: f["id"] for f in c.get("/api/tree").json()["files"]}
    book = c.post("/api/notebooks", json={"module_id": soz, "name": "Hausarbeit"}).json()
    c.post(f"/api/notebooks/{book['id']}/sources", json={"file_ids": [files["bystander.txt"], files["altklausur.txt"]]})
    nb_models = c.get(f"/api/chat/models?notebook_id={book['id']}").json()
    nb_cov = next(m for m in nb_models if m["model"] == "claude/haiku")["coverage"]
    assert nb_cov == {"shared": 1, "total": 2, "unit": "Dateien", "partial": True, "hint": "Claude durchsucht 1 von 2 Dateien"}


def test_trust_boundary_rejects_unshared_scope_with_409_and_filters_partial_scope(env):
    c, local, claude = env
    soz = folder(c, "Sozialpsychologie")
    klausuren = folder(c, "Klausuren")

    # Ohne Freigabe → 409, kein Modellaufruf, nichts gespeichert
    unshared_chat = new_chat(c, soz)["id"]
    r = send_msg(c, unshared_chat, "Was steht in der Altklausur?", model="claude/sonnet")
    assert r.status_code == 409 and "keine Dateien freigegeben" in r.json()["detail"]
    assert claude.calls == [] and local.calls == []
    assert c.get(f"/api/chats/{unshared_chat}").json()["messages"] == []

    # Unbekanntes Cloud-Modell und Ollama-Cloud-Name → 409
    assert send_msg(c, unshared_chat, "Hallo?", model="claude/unbekannt").status_code == 409
    assert send_msg(c, unshared_chat, "Hallo?", model="qwen3:cloud").status_code == 409

    # Teilweise freigegeben: Klausuren gesperrt → im Modul-Chat nie in Quellen oder Prompt, im Klausuren-Chat 409
    share(c, "Sozialpsychologie", ["anthropic"])
    share(c, "Klausuren", [])
    assert send_msg(c, new_chat(c, klausuren)["id"], "Altklausur?", model="claude/sonnet").status_code == 409

    mod_chat = new_chat(c, soz)["id"]
    r = send_msg(c, mod_chat, "Verantwortungsdiffusion Milgram Altklausur", model="claude/sonnet")
    assert r.status_code == 200
    events = [json.loads(line) for line in r.text.splitlines()]
    source_files = {s["file"] for s in events[0]["sources"]}
    assert source_files == {"bystander.txt", "milgram.txt"}
    assert "altklausur.txt" not in claude.calls[0][1][-1]["content"]
    assert "Geheime Altklausur" not in claude.calls[0][1][-1]["content"]

    # Freigabe nachträglich entzogen → auch gespeichertes chats.model wird bei der nächsten Frage mit 409 abgelehnt
    share(c, "Sozialpsychologie", [])
    assert send_msg(c, mod_chat, "Noch eine Frage?").status_code == 409
    assert len(claude.calls) == 1


def test_chat_remembers_last_model_and_stores_answering_model_per_message(env):
    c, local, claude = env
    soz = folder(c, "Sozialpsychologie")
    share(c, "Sozialpsychologie", ["anthropic"])
    chat_id = new_chat(c, soz)["id"]

    # 1. Frage lokal (Standard), 2. Frage mit Claude, 3. Frage ohne model-Feld nutzt letzte Wahl (chats.model)
    ask(c, chat_id, "Erste Frage?")
    events = [json.loads(line) for line in send_msg(c, chat_id, "Zweite Frage?", model="claude/sonnet").text.splitlines()]
    assert events[0]["model"] == "claude/sonnet" and events[-1]["model"] == "claude/sonnet"
    assert json.loads(send_msg(c, chat_id, "Dritte Frage?").text.splitlines()[-1])["model"] == "claude/sonnet"

    loaded = c.get(f"/api/chats/{chat_id}").json()
    assert loaded["model"] == "claude/sonnet"
    assert [(m["role"], m["model"]) for m in loaded["messages"]] == [
        ("user", None),
        ("assistant", "qwen2.5:7b"),
        ("user", None),
        ("assistant", "claude/sonnet"),
        ("user", None),
        ("assistant", "claude/sonnet"),
    ]
    assert len(local.calls) == 1 and len(claude.calls) == 2

    # Bereich auf nicht freigegebenes Modul ändern setzt chats.model zurück
    moved = c.patch(f"/api/chats/{chat_id}", json={"folder_id": folder(c, "Entwicklungspsychologie")}).json()
    assert moved["model"] is None


def test_shared_but_unindexed_files_return_fixed_answer_without_calling_cloud_model(env):
    c, _, claude = env
    soz = folder(c, "Sozialpsychologie")
    neu = c.post("/api/folders", json={"name": "Neu", "parent_id": soz}).json()["id"]
    c.patch(f"/api/folders/{neu}", json={"freigabe": ["anthropic"]})
    # Einzige freigegebene Datei ist noch nicht eingelesen; die anderen Ordner im Modul sind indexiert, aber lokal
    c.post("/api/files", data={"folder_id": neu}, files=[("files", ("wartet.txt", b"Noch nicht im Index"))])

    chat_id = new_chat(c, soz)["id"]
    r = send_msg(c, chat_id, "Verantwortungsdiffusion?", model="claude/haiku")
    assert r.status_code == 200
    events = [json.loads(line) for line in r.text.splitlines()]
    assert events[0]["sources"] == [] and events[0]["model"] is None
    assert "".join(e.get("text", "") for e in events).startswith("Dazu kann ich noch nichts sagen.")
    assert claude.calls == []
    saved = c.get(f"/api/chats/{chat_id}").json()["messages"]
    assert saved[1]["model"] is None


def test_fast_mode_is_ignored_for_cloud_models_and_exa_web_search_works(env, monkeypatch):
    c, _, claude = env
    soz = folder(c, "Sozialpsychologie")
    upload(c, {f"Sozialpsychologie/Notizen/extra_{n}.txt": f"Verantwortungsdiffusion Studie {n}" for n in range(20)})
    share(c, "Sozialpsychologie", ["anthropic"])
    c.put("/api/settings", json={"fast_mode": True})

    chat_id = new_chat(c, soz)["id"]
    events = [json.loads(line) for line in send_msg(c, chat_id, "Verantwortungsdiffusion?", model="claude/sonnet").text.splitlines()]
    assert len(events[0]["sources"]) == chat.CLOUD_SOURCES  # statt FAST_SOURCES (3)
    system = claude.calls[0][1][0]["content"]
    assert "Fasse dich kurz" not in system
    assert "erschließen" in system and chat.NOTHING_FOUND in system and "Prüfe genau" not in system  # Schlüsse nur bei Cloud-Modellen

    c.put("/api/settings", json={"short_answers": True})  # „Kurz“ gilt auch für Cloud-Modelle
    events = [json.loads(line) for line in send_msg(c, chat_id, "Verantwortungsdiffusion?", model="claude/sonnet").text.splitlines()]
    assert len(events[0]["sources"]) == chat.CLOUD_SOURCES
    assert "Fasse dich kurz" in claude.calls[1][1][0]["content"]

    # Internetsuche (Exa) mit Cloud-Modell: keine lokalen Dateien, Antwort von Claude
    monkeypatch.setattr(exa, "search", lambda key, q, n: [{"url": "https://example.org/p", "label": "Web (example.org)", "text": "Webtext"}])
    c.put("/api/settings", json={"exa_api_key": "exa_k", "web_search": True})
    events = [json.loads(line) for line in send_msg(c, chat_id, "Webfrage?", model="claude/opus").text.splitlines()]
    assert events[0]["sources"][0]["url"] == "https://example.org/p"
    assert claude.calls[-1][0] == "claude/opus"
    assert "aus einer Internetsuche" in claude.calls[-1][1][0]["content"] and chat.WEB_NOTHING_FOUND in claude.calls[-1][1][0]["content"]


def test_warmup_skips_cloud_models(env, monkeypatch):
    c, _, _ = env
    loaded = []

    class Now:
        def __init__(self, target, args, daemon):
            self.run = lambda: target(*args)

        def start(self):
            self.run()

    monkeypatch.setattr(chat, "Thread", Now)
    monkeypatch.setattr(chat, "warm_up", lambda settings, model: loaded.append(model))

    assert c.post("/api/warmup", json={"model": "claude/sonnet"}).status_code == 200
    assert c.post("/api/warmup", json={"model": "qwen3:cloud"}).status_code == 200
    assert c.post("/api/warmup", json={"model": "llama3.2:3b"}).status_code == 200
    assert loaded == ["llama3.2:3b"]

    sent = []
    monkeypatch.setattr(providers.httpx, "post", lambda url, **kw: sent.append((url, kw["json"])))
    settings = {"ollama_url": "http://127.0.0.1:11434", "embed_model": "bge-m3", "provider": "ollama", "num_ctx": 8192}
    providers.warm_up(settings, "claude/sonnet")
    assert [url for url, _ in sent] == ["http://127.0.0.1:11434/api/embed"]


@pytest.mark.usefixtures("telemetry_on")
def test_telemetry_records_only_allowlisted_models_and_anbieter(env):
    c, _, _ = env
    soz = folder(c, "Sozialpsychologie")
    share(c, "Sozialpsychologie", ["anthropic"])
    chat_id = new_chat(c, soz)["id"]

    send_msg(c, chat_id, "Frage 1?", model="claude/sonnet")
    c.put("/api/settings", json={"short_answers": True})
    send_msg(c, chat_id, "Frage 2?", model="geheimes-eigenes-modell:7b")

    events = c.get("/api/events?limit=50").json()
    answers = [e["props"] for e in events if e["name"] == "chat_answer"]
    assert (answers[1]["modell"], answers[1]["anbieter"], answers[1]["schnellmodus"]) == ("claude/sonnet", "anthropic", False)
    assert (answers[0]["modell"], answers[0]["anbieter"]) == ("andere", "lokal")
    assert (answers[1]["kurz"], answers[0]["kurz"]) == (False, True)
    dump = json.dumps(events, ensure_ascii=False)
    for secret in ("geheimes-eigenes-modell", "Sozialpsychologie", "Notizen", "Klausuren"):
        assert secret not in dump


def test_notebook_name_and_description_never_go_to_cloud(env):
    c, local, claude = env
    soz = folder(c, "Sozialpsychologie")
    share(c, "Notizen", ["anthropic"])
    files = {f["name"]: f["id"] for f in c.get("/api/tree").json()["files"]}
    book = c.post("/api/notebooks", json={"module_id": soz, "name": "Geheimprojekt", "description": "Vertrauliche Gliederung"}).json()
    c.post(f"/api/notebooks/{book['id']}/sources", json={"file_ids": [files["bystander.txt"]]})
    chat_id = c.post("/api/chats", json={"notebook_id": book["id"]}).json()["id"]

    assert send_msg(c, chat_id, "Was ist Verantwortungsdiffusion?", model="claude/sonnet").status_code == 200
    sent = json.dumps(claude.calls[-1][1], ensure_ascii=False)
    assert "Verantwortungsdiffusion" in sent and "Geheimprojekt" not in sent and "Vertrauliche" not in sent

    send_msg(c, chat_id, "Und lokal?", model="qwen2.5:7b")  # lokal bleibt die Projektinformation dabei
    assert "Vertrauliche Gliederung" in json.dumps(local.calls[-1], ensure_ascii=False)
