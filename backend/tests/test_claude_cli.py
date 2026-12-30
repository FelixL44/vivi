"""Claude über die CLI (FEL-170): Aufruf ohne Werkzeuge/Sitzung, nichts in der Prozessliste, feste Fehlermeldungen.

Statt der echten CLI läuft ein Fake-„claude“ im PATH (Netzsperre bleibt). Was die echte CLI mit diesen Schaltern
tut, wurde am 13.12.2026 von Hand geprüft (siehe providers.ClaudeCLI).
"""

import json
import os
import stat
import sys
import threading
import time

import pytest

from studirag import providers, telemetry
from studirag.providers import CLI_LIMIT, CLI_LOGIN, CLI_ONLY_CHAT, ClaudeCLI, ProviderError

FAKE = r'''#!{python}
import json, os, sys, time
log = os.environ["FAKE_LOG"]
mode = os.environ.get("FAKE_MODE", "ok")
if sys.argv[1:3] == ["auth", "status"]:
    print(json.dumps({{"loggedIn": mode != "logged_out"}}))
    sys.exit(0)
args = sys.argv[1:]
system = args[args.index("--system-prompt-file") + 1]
json.dump({{"argv": args, "stdin": sys.stdin.read(), "cwd": os.getcwd(), "pid": os.getpid(),
           "disable_mentions": os.environ.get("CLAUDE_CODE_DISABLE_FILE_MENTIONS"),
           "system": open(system).read(), "system_mode": oct(os.stat(system).st_mode & 0o777)}}, open(log, "w"))
def out(e): print(json.dumps(e), flush=True)
def delta(t): out({{"type": "stream_event", "event": {{"type": "content_block_delta", "delta": {{"type": "text_delta", "text": t}}}}}})
out({{"type": "system", "subtype": "init", "tools": [], "mcp_servers": []}})
if mode == "ok":
    out({{"type": "stream_event", "event": {{"type": "content_block_delta", "delta": {{"type": "thinking_delta", "thinking": "hm"}}}}}})
    delta("\n "); delta("Hallo"); delta(" Welt [1]")
    out({{"type": "result", "subtype": "success", "is_error": False, "stop_reason": "end_turn"}})
elif mode == "hang":
    delta("Hallo"); time.sleep(60)
elif mode == "login":
    out({{"type": "result", "is_error": True, "api_error_status": 401, "result": "Invalid API key · Please run /login"}})
elif mode == "limit":
    out({{"type": "rate_limit_event", "rate_limit_info": {{"status": "rejected"}}}})
    out({{"type": "result", "is_error": True, "api_error_status": 429, "result": "rate limited /home/x"}})
elif mode == "crash":
    sys.exit(1)
'''

MESSAGES = [{"role": "system", "content": "Systemregeln"}, {"role": "user", "content": "Quellen:\n\n[1] geheim.pdf, S. 3\nInhalt"}]


@pytest.fixture
def cli(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "claude"
    exe.write_text(FAKE.format(python=sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log.json"))
    monkeypatch.setattr(providers, "CLI_WORKDIR", tmp_path / "vivi-cli")

    def run(mode="ok", model="claude/sonnet"):
        run.mode(mode)
        return ClaudeCLI().chat_stream(model, MESSAGES)

    run.mode = lambda mode: monkeypatch.setenv("FAKE_MODE", mode)
    run.log = lambda: json.loads((tmp_path / "log.json").read_text())
    run.workdir = tmp_path / "vivi-cli"
    return run


def test_streams_text_without_tools_session_or_content_in_argv(cli):
    assert list(cli()) == ["Hallo", " Welt [1]"]  # Leerraum vorn und Gedanken fallen weg
    log = cli.log()
    argv = log["argv"]
    assert argv[argv.index("--tools") + 1] == "" and argv[argv.index("--setting-sources") + 1] == ""
    assert {"--no-session-persistence", "--strict-mcp-config", "-p"} <= set(argv) and "--bare" not in argv
    assert json.loads(argv[argv.index("--mcp-config") + 1]) == {"mcpServers": {}}
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert not any("geheim" in a or "Systemregeln" in a for a in argv)  # nichts davon in der Prozessliste
    assert log["stdin"] == MESSAGES[1]["content"]
    assert log["system"] == "Systemregeln" and log["system_mode"] == "0o600"
    assert os.path.realpath(log["cwd"]) == os.path.realpath(cli.workdir)
    assert list(cli.workdir.iterdir()) == []  # Systemprompt-Datei wieder gelöscht


def test_stopping_early_ends_the_cli_process(cli):
    tokens = cli("hang")
    assert next(tokens) == "Hallo"
    started = time.monotonic()
    tokens.close()  # wie chat._close, wenn der Browser die Verbindung trennt
    assert time.monotonic() - started < 5
    with pytest.raises(ProcessLookupError):
        os.kill(cli.log()["pid"], 0)


def test_stop_button_ends_the_cli_process_from_another_thread(cli):
    provider = ClaudeCLI()
    provider.abort = providers.Abort()
    cli.mode("hang")
    tokens = provider.chat_stream("claude/sonnet", MESSAGES)
    assert next(tokens) == "Hallo"
    threading.Timer(0.2, provider.abort.stop).start()
    with pytest.raises(providers.ProviderError):
        next(tokens)  # wartet, bis der Prozess endet
    with pytest.raises(ProcessLookupError):
        os.kill(cli.log()["pid"], 0)


@pytest.mark.parametrize("mode, message, code", [
    ("login", CLI_LOGIN, "claude_nicht_angemeldet"),
    ("limit", CLI_LIMIT, "claude_kontingent"),
    ("crash", providers.INCOMPLETE_REPLY, "modell_fehler"),
])  # fmt: skip
def test_errors_become_fixed_messages_without_cli_text(cli, mode, message, code):
    with pytest.raises(ProviderError) as e:
        list(cli(mode))
    assert str(e.value) == message and telemetry.error_code(e.value) == code
    assert list(cli.workdir.iterdir()) == []


def test_models_only_when_logged_in(cli, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok")
    assert ClaudeCLI().list_models() == ["claude/opus", "claude/sonnet", "claude/haiku"]
    monkeypatch.setenv("FAKE_MODE", "logged_out")
    assert ClaudeCLI().list_models() == []
    monkeypatch.setenv("PATH", "/nonexistent")
    assert ClaudeCLI().list_models() == []
    with pytest.raises(ProviderError, match="nicht eingerichtet"):
        ClaudeCLI().chat_stream("claude/sonnet", MESSAGES)


def test_only_chat_and_only_claude_models(cli):
    with pytest.raises(ProviderError) as e:
        ClaudeCLI().complete_json("claude/sonnet", MESSAGES, {})
    assert str(e.value) == CLI_ONLY_CHAT
    with pytest.raises(ProviderError, match="nicht installiert"):
        cli(model="qwen2.5:7b")


def test_file_mentions_are_disabled_and_at_paths_neutralised_for_cloud(client, cli, paragraphs_as_pages):
    mid = client.post("/api/folders", json={"name": "Sozialpsychologie"}).json()["id"]
    client.patch(f"/api/folders/{mid}", json={"freigabe": ["anthropic"]})
    text = '# Notiz @~/geheim.md\n\nSiehe @/etc/passwd, @~/vivi.txt und @"../geheim.md" zur Erklärung.'
    client.post("/api/files", data={"folder_id": mid}, files=[("files", ("skript.md", text.encode()))])
    client.app.state.indexer.drain()

    chat_id = client.post("/api/chats", json={"folder_id": mid}).json()["id"]
    r = client.post(f"/api/chats/{chat_id}/messages", json={"content": "Erklärung?", "model": "claude/sonnet"})
    assert r.status_code == 200
    log = cli.log()
    assert log["disable_mentions"] == "1"
    for bad in ("@/", "@~", '@"', "@."):
        assert bad not in log["stdin"]


