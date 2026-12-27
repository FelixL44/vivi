"""Updates der Mac-App: Signatur, Zustimmung, kaputte Pakete (updates.py) und der Wechsel im Starter (macos/launcher.py).
Ohne Netz (Download ist ersetzt) und ohne echten privaten Schlüssel."""
import base64
import hashlib
import importlib.util
import io
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from studirag import main, updates

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def signed(tmp_path, monkeypatch):
    key = Ed25519PrivateKey.generate()
    public = tmp_path / "public.pem"
    public.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    monkeypatch.setattr(updates, "PUBLIC_KEY", public)

    def make(data=b"ZIP", version="9.0.0"):
        payload = json.dumps({"version": version, "notes": "Testversion", "sha256": hashlib.sha256(data).hexdigest()}).encode()
        return {"payload": base64.b64encode(payload).decode(), "signature": base64.b64encode(key.sign(payload)).decode()}

    return make


@pytest.fixture
def mac_app(tmp_path, monkeypatch):
    """Wie vom Starter gestartet: Installationsordner, Update-Anfrage, uv."""
    home = tmp_path / "Vivi"
    monkeypatch.setenv("VIVI_INSTALL_ROOT", str(home))
    monkeypatch.setenv("VIVI_UPDATE_REQUEST", str(home / "request"))
    monkeypatch.setenv("VIVI_UV", "/bin/false")
    return home


def serve(monkeypatch, files: dict[str, bytes]):
    calls = []

    def download(name, sink, limit):
        calls.append(name)
        if isinstance(files[name], Exception):
            raise files[name]
        sink.write(files[name])

    monkeypatch.setattr(updates, "download", download)
    return calls


def package(entries: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, text in entries.items():
            archive.writestr(name, text)
    return buf.getvalue()


def test_settings_show_version_and_hide_manifest(client):
    s = client.get("/api/settings").json()
    assert s["app_version"] == updates.version(updates.ROOT)
    assert s["updates_managed"] is False and s["auto_updates"] is None and s["update_failed"] is False
    assert "update_manifest" not in s and "update_checked" not in s


def test_only_with_consent_at_most_daily(client, signed, mac_app, monkeypatch):
    monkeypatch.setattr(updates, "version", lambda root: "1.0.0")
    calls = serve(monkeypatch, {"latest.json": json.dumps(signed(version="1.10.0")).encode()})
    auto = "/api/updates/check?automatic=true"
    assert client.post(auto).json()["available"] is None
    assert calls == []  # nicht gefragt: kein Netz
    client.put("/api/settings", json={"auto_updates": True})
    assert client.post(auto).json()["available"]["version"] == "1.10.0"  # 1.10 > 1.9, nicht als Text verglichen
    assert client.post(auto).json()["available"]
    assert calls == ["latest.json"]  # zweites Öffnen am selben Tag: aus dem Speicher
    assert client.post("/api/updates/check").json()["available"]  # per Knopf: immer frisch
    assert len(calls) == 2


def test_automatic_check_never_runs_outside_the_mac_app(client, signed, monkeypatch):
    calls = serve(monkeypatch, {"latest.json": json.dumps(signed()).encode()})
    client.put("/api/settings", json={"auto_updates": True})
    assert client.post("/api/updates/check?automatic=true").json() == {"current": updates.version(updates.ROOT), "available": None, "managed": False}
    assert calls == []
    assert client.post("/api/updates/install/9.0.0").status_code == 400


def test_modified_notes_rejected(client, signed, monkeypatch):
    envelope = signed()
    envelope["payload"] = base64.b64encode(base64.b64decode(envelope["payload"]).replace(b"Testversion", b"Manipuliert")).decode()
    serve(monkeypatch, {"latest.json": json.dumps(envelope).encode()})
    r = client.post("/api/updates/check")
    assert r.status_code == 400 and "Internet" in r.json()["detail"]


@pytest.mark.usefixtures("telemetry_on")
@pytest.mark.parametrize("failure", ["truncated", "path", "interrupted", "downgrade", "incomplete"])
def test_failed_install_keeps_everything(client, signed, mac_app, monkeypatch, failure):
    data = package({"Vivi/backend/../outside": "x"} if failure == "path" else {"Vivi/backend/pyproject.toml": '[project]\nversion = "9.0.0"\n'})
    wanted = "0.0.1" if failure == "downgrade" else "9.0.0"
    serve(monkeypatch, {"latest.json": json.dumps(signed(data, wanted)).encode(),
                        "Vivi-9.0.0.zip": OSError() if failure == "interrupted" else data[:10] if failure == "truncated" else data})
    client.app.state.restart_update = lambda: pytest.fail("unerwarteter Neustart")
    assert client.post("/api/updates/check").status_code == 200
    assert client.post(f"/api/updates/install/{wanted}").status_code in (400, 409)
    assert not [p for p in (mac_app / "versions").glob("*") if p.is_dir()] if (mac_app / "versions").exists() else True
    assert not (mac_app / "outside").exists() and not (mac_app / "versions/outside").exists()
    assert client.app.state.update_target is None
    counted = [e["props"] for e in client.get("/api/events").json() if e["name"] == "update_installed"]
    assert counted == ([] if failure == "downgrade" else [{"erfolg": False}])


@pytest.mark.usefixtures("telemetry_on")
def test_started_update_is_reported_once(client, tmp_path, monkeypatch):
    ready = tmp_path / "ready"
    monkeypatch.setenv("VIVI_UPDATE_READY", str(ready))
    main._report_ready(client.app)
    main._report_ready(client.app)  # Fenster neu geladen
    assert ready.exists()
    assert [e["props"] for e in client.get("/api/events").json() if e["name"] == "update_installed"] == [{"erfolg": True}]


def test_install_unpacks_only_app_code_and_restarts(client, signed, mac_app, monkeypatch):
    data = package({
        "Vivi/backend/pyproject.toml": '[project]\nversion = "9.0.0"\n',
        "Vivi/backend/studirag/main.py": "# neu\n",
        "Vivi/frontend/dist/index.html": "<html>",
        "Vivi/Einrichten.command": "rm -rf ~",  # nicht Teil des App-Codes: wird nicht entpackt
        "Vivi/frontend/src/App.tsx": "x",
    })
    serve(monkeypatch, {"latest.json": json.dumps(signed(data)).encode(), "Vivi-9.0.0.zip": data})
    synced, restarted = [], []
    monkeypatch.setattr(updates.subprocess, "run", lambda cmd, **kw: synced.append((cmd, kw)))
    client.app.state.restart_update = lambda: restarted.append(True)
    client.post("/api/updates/check")
    assert client.post("/api/updates/install/9.0.0").json() == {"restarting": True}
    target = client.app.state.update_target
    assert target.parent == (mac_app / "versions").resolve() and target.name.startswith("9.0.0-")
    assert sorted(str(p.relative_to(target)) for p in target.rglob("*") if p.is_file()) == [
        "backend/pyproject.toml", "backend/studirag/main.py", "frontend/dist/index.html"]
    (cmd, kw), = synced
    assert cmd[:4] == ["/bin/false", "sync", "--frozen", "--no-dev"] and kw["env"]["UV_PROJECT_ENVIRONMENT"] == str(target / "backend/.venv")
    assert restarted == [True]


# --- Starter --------------------------------------------------------------------------------------------------------

@pytest.fixture
def launcher(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("vivi_launcher", REPO / "macos/launcher.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    home = tmp_path / "Vivi"
    monkeypatch.setattr(module, "HOME", home)
    monkeypatch.setattr(module, "VERSIONS", home / "versions")
    monkeypatch.setattr(module, "SEED", tmp_path / "seed")
    module.VERSIONS.mkdir(parents=True)
    data = tmp_path / "Daten"
    monkeypatch.setenv("STUDIRAG_DATA", str(data))
    db = data / ".studirag/studirag.db"
    db.parent.mkdir(parents=True)
    with closing_db(db) as con:
        con.execute("CREATE TABLE cards (back TEXT)")
        con.execute("INSERT INTO cards VALUES ('Testantwort')")
    module.db = db
    return module


def closing_db(path):
    con = sqlite3.connect(path)

    class Ctx:
        def __enter__(self):
            return con

        def __exit__(self, *exc):
            con.commit()
            con.close()

    return Ctx()


def version_dir(launcher, name: str, version: str) -> str:
    folder = launcher.VERSIONS / name if name != "seed" else launcher.SEED
    (folder / "backend/.venv/bin").mkdir(parents=True)
    (folder / "backend/.venv/bin/python").touch()
    (folder / "backend/pyproject.toml").write_text(f'[project]\nversion = "{version}"\n')
    return name


class Process:
    def __init__(self, code):
        self.returncode = code

    def wait(self):
        return self.returncode

    def poll(self):
        return self.returncode

    def kill(self):
        pass


@pytest.mark.parametrize("bad_start", [False, True])
def test_launcher_switches_only_after_the_new_version_starts(launcher, monkeypatch, bad_start):
    version_dir(launcher, "seed", "1.0.0")
    launcher.record(launcher.HOME / "active.json", version_dir(launcher, "1.0.0-alt", "1.0.0"))
    targets = ["1.1.0-neu", "1.2.0-neuer"]
    started = []

    def start(folder, args, **env):
        started.append((folder.name, env))
        if "VIVI_UPDATE_FAILED" in env:
            return Process(0)
        if "VIVI_UPDATE_READY" in env:
            if bad_start:  # neue Version zerstört Daten und stürzt ab
                with closing_db(launcher.db) as con:
                    con.execute("DELETE FROM cards")
                return Process(1)
            Path(env["VIVI_UPDATE_READY"]).touch()
        ready_updates = [n for n, e in started if "VIVI_UPDATE_REQUEST" in e]
        if len(ready_updates) <= len(targets):
            name = version_dir(launcher, targets[len(ready_updates) - 1], targets[len(ready_updates) - 1].split("-")[0])
            Path(env["VIVI_UPDATE_REQUEST"]).write_text(name)
            return Process(launcher.UPDATE)
        return Process(0)

    monkeypatch.setattr(launcher, "start", start)
    monkeypatch.setattr(launcher, "setup", lambda: pytest.fail("keine Einrichtung nötig"))
    assert launcher.launch(["--window"]) == 0
    with closing_db(launcher.db) as con:
        assert con.execute("SELECT back FROM cards").fetchone() == ("Testantwort",)
    assert not (launcher.HOME / "transition.json").exists()
    active = launcher.read(launcher.HOME / "active.json")
    if bad_start:
        assert active == "1.0.0-alt" and started[-1] == ("1.0.0-alt", started[-1][1]) and "VIVI_UPDATE_FAILED" in started[-1][1]
        assert not (launcher.VERSIONS / "1.1.0-neu").exists()
    else:
        assert active == "1.2.0-neuer"
        assert sorted(p.name for p in launcher.VERSIONS.iterdir()) == ["1.1.0-neu", "1.2.0-neuer"]  # vorige bleibt als Rückweg
    assert not launcher.db.with_name("before-vivi-update.db").exists()


def test_launcher_first_start_installs_the_bundled_version(launcher, monkeypatch):
    version_dir(launcher, "seed", "1.0.0")
    monkeypatch.setattr(launcher, "setup", lambda: version_dir(launcher, "1.0.0-erst", "1.0.0"))
    started = []
    monkeypatch.setattr(launcher, "start", lambda folder, args, **env: started.append((folder.name, env)) or Process(0))
    assert launcher.launch(["--window"]) == 0
    assert launcher.read(launcher.HOME / "active.json") == "1.0.0-erst"
    assert started == [("1.0.0-erst", {"VIVI_UPDATE_REQUEST": str(launcher.HOME / "request")})]  # ohne Probelauf


def test_launcher_newer_dmg_is_tried_like_an_update(launcher, monkeypatch):
    version_dir(launcher, "seed", "2.0.0")
    launcher.record(launcher.HOME / "active.json", version_dir(launcher, "1.0.0-alt", "1.0.0"))
    monkeypatch.setattr(launcher, "setup", lambda: version_dir(launcher, "2.0.0-dmg", "2.0.0"))

    def start(folder, args, **env):
        Path(env["VIVI_UPDATE_READY"]).touch()
        return Process(0)

    monkeypatch.setattr(launcher, "start", start)
    assert launcher.launch([]) == 0
    assert launcher.read(launcher.HOME / "active.json") == "2.0.0-dmg"


def test_launcher_rejects_foreign_version_names(launcher):
    for bad in ("../../etc", "1.0.0-a/b", "x", None):
        with pytest.raises(ValueError):
            launcher.folder_for(bad)
        assert not launcher.usable(bad)
