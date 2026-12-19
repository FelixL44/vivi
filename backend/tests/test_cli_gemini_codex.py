"""Gemini und ChatGPT über ihre CLIs: Aufruf ohne Werkzeuge, eigenes Profil, nichts in argv, feste Fehlermeldungen.

Statt der echten CLIs laufen Fakes im PATH (Netzsperre bleibt). Was die echten CLIs mit diesen Schaltern tun,
wurde am 19.12.2026 gegen einen lokalen Fake-Server mitgeschnitten (siehe providers.GeminiCLI / CodexCLI).
"""

import json
import os
import stat
import sys
import tempfile

import pytest

from studirag import providers, telemetry
from studirag.providers import CodexCLI, GeminiCLI, ProviderError

FAKE_GEMINI = r'''#!{python}
import json, os, sys
mode = os.environ.get("FAKE_MODE", "ok")
home = os.environ["GEMINI_CLI_HOME"]
chats = os.path.join(home, ".gemini", "tmp", "vivi-cli", "chats")
os.makedirs(chats, exist_ok=True)
open(os.path.join(chats, "session.jsonl"), "w").write("Frage + Quellen")  # wie die echte CLI
json.dump({{"argv": sys.argv[1:], "stdin": sys.stdin.read(), "cwd": os.getcwd(), "home": home,
           "system": open(os.environ["GEMINI_SYSTEM_MD"]).read(),
           "settings": json.load(open(os.path.join(home, ".gemini", "settings.json"))),
           "policy": open(sys.argv[sys.argv.index("--admin-policy") + 1]).read(),
           "creds": os.path.islink(os.path.join(home, ".gemini", "oauth_creds.json"))}}, open(os.environ["FAKE_LOG"], "w"))
def out(e): print(json.dumps(e), flush=True)
out({{"type": "init", "model": "pro"}})
out({{"type": "message", "role": "user", "content": "Frage"}})
if mode == "ok":
    out({{"type": "error", "message": "nur ein Hinweis"}})
    for t in ["\n", "Hallo", " Welt [1]"]:
        out({{"type": "message", "role": "assistant", "content": t, "delta": True}})
    out({{"type": "result", "status": "success"}})
elif mode == "login":
    out({{"type": "result", "status": "error", "error": {{"type": "Error", "message": "Please log in /Users/x/.gemini"}}}})
elif mode == "limit":
    out({{"type": "result", "status": "error", "error": {{"type": "Error", "message": "[API Error: 429 RESOURCE_EXHAUSTED]"}}}})
'''

FAKE_CODEX = r'''#!{python}
import json, os, sys
mode = os.environ.get("FAKE_MODE", "ok")
if sys.argv[1:3] == ["login", "status"]:
    print("Not logged in" if mode == "logged_out" else "Logged in using ChatGPT")
    sys.exit(1 if mode == "logged_out" else 0)
args = sys.argv[1:]
settings = [args[i + 1] for i, a in enumerate(args) if a == "-c"]
system = json.loads(next(s for s in settings if s.startswith("model_instructions_file=")).split("=", 1)[1])
json.dump({{"argv": args, "stdin": sys.stdin.read(), "cwd": os.getcwd(), "home": os.environ["HOME"],
           "codex_home": os.environ["CODEX_HOME"], "system": open(system).read(),
           "auth": os.path.islink(os.path.join(os.environ["CODEX_HOME"], "auth.json"))}}, open(os.environ["FAKE_LOG"], "w"))
def out(e): print(json.dumps(e), flush=True)
out({{"type": "thread.started", "thread_id": "t"}})
out({{"type": "turn.started"}})
if mode == "ok":
    out({{"type": "item.completed", "item": {{"id": "r", "type": "reasoning", "text": "Gedanken"}}}})
    out({{"type": "item.updated", "item": {{"id": "a", "type": "agent_message", "text": "Hallo"}}}})
    out({{"type": "item.completed", "item": {{"id": "a", "type": "agent_message", "text": "Hallo Welt [1]"}}}})
    out({{"type": "turn.completed", "usage": {{}}}})
elif mode == "login":
    out({{"type": "error", "message": "401 Unauthorized /Users/x"}})
    out({{"type": "turn.failed", "error": {{"message": "401 Unauthorized /Users/x"}}}})
elif mode == "limit":
    out({{"type": "turn.failed", "error": {{"message": "You've hit your usage limit"}}}})
elif mode == "retry":
    out({{"type": "error", "message": "Reconnecting... 1/5"}})
    out({{"type": "item.completed", "item": {{"id": "a", "type": "agent_message", "text": "Doch noch [1]"}}}})
    out({{"type": "turn.completed"}})
'''

MESSAGES = [{"role": "system", "content": "Systemregeln"}, {"role": "user", "content": "Quellen:\n\n[1] geheim.pdf, S. 3\nInhalt"}]


@pytest.fixture
def fake(tmp_path, monkeypatch):
    bin_dir, home = tmp_path / "bin", tmp_path / "home"
    bin_dir.mkdir()
    for name, script in (("gemini", FAKE_GEMINI), ("codex", FAKE_CODEX)):
        exe = bin_dir / name
        exe.write_text(script.format(python=sys.executable))
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    (home / ".gemini").mkdir(parents=True)
    (home / ".gemini/oauth_creds.json").write_text("{}")
    (home / ".gemini/GEMINI.md").write_text("MERKWORT")  # darf nie mitgehen: eigenes Profil
    (home / ".codex").mkdir()
    (home / ".codex/auth.json").write_text("{}")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log.json"))
    monkeypatch.setattr(providers, "CLI_WORKDIR", tmp_path / "vivi-cli")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()

    def run(cls, mode="ok"):
        monkeypatch.setenv("FAKE_MODE", mode)
        model = next(m for m, (a, _) in providers.CLOUD_MODELS.items() if a == cls.anbieter)  # erstes Modell des Anbieters
        return cls().chat_stream(model, MESSAGES)

    run.log = lambda: json.loads((tmp_path / "log.json").read_text())
    run.tmp, run.home = tmp_path, home
    return run


def test_gemini_streams_text_with_own_profile_and_no_tools(fake):
    assert "".join(fake(GeminiCLI)) == "Hallo Welt [1]"
    log = fake.log()
    argv = log["argv"]
    assert argv[argv.index("--model") + 1] == "pro" and argv[argv.index("--output-format") + 1] == "stream-json"
    assert argv[argv.index("--extensions") + 1] == "none" and "--allowed-mcp-server-names" in argv
    assert 'toolName = "*"' in log["policy"] and 'decision = "deny"' in log["policy"]
    assert "geheim" not in json.dumps(argv) and "geheim.pdf" in log["stdin"] and log["system"] == "Systemregeln"
    assert log["home"] != str(fake.home) and log["creds"]  # eigenes Profil, nur die Anmeldung verlinkt
    assert log["settings"]["context"] == {"fileName": ["VIVI_KEIN_KONTEXT.md"], "memoryBoundaryMarkers": [], "includeDirectoryTree": False}
    assert log["settings"]["telemetry"]["enabled"] is False and log["cwd"] == str(providers.CLI_WORKDIR)
    assert not list(providers.CLI_WORKDIR.iterdir())  # Systemprompt-Datei wieder weg
    assert not (fake.tmp / "tmp/vivi-gemini/.gemini/tmp").exists()  # mitgeschriebene Sitzung gelöscht


def test_codex_streams_only_new_text_with_tools_off(fake):
    assert "".join(fake(CodexCLI)) == "Hallo Welt [1]"
    log = fake.log()
    argv = log["argv"]
    assert argv[:2] == ["exec", "--json"] and "--ephemeral" in argv and "--ignore-user-config" in argv
    assert argv[argv.index("--sandbox") + 1] == "read-only" and "--model" not in argv  # Standardmodell der CLI
    disabled = {argv[i + 1] for i, a in enumerate(argv) if a == "--disable"}
    assert {"shell_tool", "unified_exec", "view_image", "browser_use", "computer_use", "plugins"} <= disabled
    assert {'web_search="disabled"', "project_doc_max_bytes=0", "features.tool_search=false"} <= set(argv)
    assert "geheim" not in json.dumps(argv) and "geheim.pdf" in log["stdin"] and log["system"] == "Systemregeln"
    assert log["home"] != str(fake.home) and log["codex_home"] == os.path.join(log["home"], ".codex") and log["auth"]


def test_codex_retry_notice_is_not_an_error(fake):
    assert "".join(fake(CodexCLI, "retry")) == "Doch noch [1]"


@pytest.mark.parametrize("cls, mode, message, code", [
    (GeminiCLI, "login", "Gemini ist nicht angemeldet", "gemini_nicht_angemeldet"),
    (GeminiCLI, "limit", "Gemini-Kontingent", "gemini_kontingent"),
    (CodexCLI, "login", "ChatGPT ist nicht angemeldet", "chatgpt_nicht_angemeldet"),
    (CodexCLI, "limit", "ChatGPT-Kontingent", "chatgpt_kontingent"),
])
def test_errors_become_fixed_messages_without_cli_text(fake, cls, mode, message, code):
    with pytest.raises(ProviderError) as e:
        "".join(fake(cls, mode))
    assert message in str(e.value) and "/Users" not in str(e.value)
    assert telemetry.error_code(e.value) == code


def test_models_only_when_logged_in_and_only_chat(fake, monkeypatch):
    assert GeminiCLI().list_models() == ["gemini/pro", "gemini/flash"]
    assert CodexCLI().list_models() == ["chatgpt/standard"]
    monkeypatch.setenv("FAKE_MODE", "logged_out")
    assert CodexCLI().list_models() == []
    (fake.home / ".gemini/oauth_creds.json").unlink()
    assert GeminiCLI().list_models() == []
    with pytest.raises(ProviderError, match="nur für den Chat"):
        GeminiCLI().complete_json("gemini/pro", MESSAGES, {})
    with pytest.raises(ProviderError):  # fremdes Modell nie an die falsche CLI
        next(CodexCLI().chat_stream("claude/opus", MESSAGES))
