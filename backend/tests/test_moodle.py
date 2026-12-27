"""Moodle verbinden und neue Dateien holen: httpx.MockTransport statt Netz (die Netzsperre aus conftest bleibt)."""

import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from conftest import folder
from studirag import moodle

URL = "https://moodle.example.edu"
TOKEN = "a" * 32


class FakeMoodle:
    def __init__(self):
        self.files = {"VL01_Einführung.pdf": b"%PDF folien", "Mallinson 2020.pdf": b"%PDF paper"}
        self.requests: list[httpx.Request] = []
        self.token_ok = True

    def contents(self):
        return [{"name": "Woche 1", "modules": [
            {"modname": "resource", "contents": [
                {"type": "file", "filename": n, "filesize": len(b), "fileurl": f"{URL}/pluginfile.php/7/mod_resource/content/1/{n}?forcedownload=1"}
                for n, b in self.files.items()]},
            {"modname": "forum", "contents": [{"type": "file", "filename": "x.pdf", "fileurl": f"{URL}/pluginfile.php/9/x.pdf"}]},
        ]}]

    def handle(self, request: httpx.Request):
        self.requests.append(request)
        assert request.url.host == "moodle.example.edu"
        if request.url.path == "/webservice/rest/server.php":
            form = parse_qs(request.content.decode())
            if not self.token_ok or form["wstoken"] != [TOKEN]:
                return httpx.Response(200, json={"exception": "x", "errorcode": "invalidtoken", "message": "/geheim"})
            fn = form["wsfunction"][0]
            if fn == "core_webservice_get_site_info":
                return httpx.Response(200, json={"userid": 5, "sitename": "Test-Moodle", "siteurl": URL})
            if fn == "core_enrol_get_users_courses":
                return httpx.Response(200, json=[{"id": 42, "fullname": "Sozialpsychologie WS26"}])
            if fn == "core_course_get_contents":
                return httpx.Response(200, json=self.contents())
        if request.url.path.startswith("/webservice/pluginfile.php/"):
            assert request.url.params["token"] == TOKEN
            return httpx.Response(200, content=self.files[request.url.path.rsplit("/", 1)[1]])
        return httpx.Response(404)


@pytest.fixture
def fake(monkeypatch):
    m = FakeMoodle()
    monkeypatch.setattr(moodle, "_client", lambda: httpx.Client(transport=httpx.MockTransport(m.handle)))
    return m


def connect(c):
    launch = c.post("/api/connections/moodle/start", json={"url": "moodle.example.edu/my/"}).json()["launch"]
    assert launch.startswith(f"{URL}/admin/tool/mobile/launch.php?")
    passport = parse_qs(urlsplit(launch).query)["passport"][0]
    sig = hashlib.md5((URL + passport).encode()).hexdigest()
    return c.post("/api/connections/moodle/finish", json={"link": "moodlemobile://token=" + base64.b64encode(f"{sig}:::{TOKEN}".encode()).decode()})


def test_login_stores_token_but_never_shows_it(client, fake):
    assert connect(client).json() == {"site": "Test-Moodle"}
    settings = client.get("/api/settings").json()
    assert settings["moodle_connected"] and TOKEN not in str(settings)
    assert client.get("/api/connections").json()["moodle"]
    client.delete("/api/connections/moodle")
    assert not client.get("/api/settings").json()["moodle_connected"]


def test_link_from_another_login_is_rejected(client, fake):
    client.post("/api/connections/moodle/start", json={"url": URL})
    link = "moodlemobile://token=" + base64.b64encode(f"{'0' * 32}:::{TOKEN}".encode()).decode()
    r = client.post("/api/connections/moodle/finish", json={"link": link})
    assert r.status_code == 400 and "gehört nicht" in r.json()["detail"]
    assert not client.get("/api/settings").json()["moodle_connected"]


def test_only_https_moodle_addresses():
    assert moodle.site_url("moodle.univie.ac.at/login/index.php") == "https://moodle.univie.ac.at"
    for bad in ("http://moodle.example.edu", "https://user:pw@moodle.example.edu", "https://moodle.example.edu:8080"):
        with pytest.raises(moodle.UserError):
            moodle.site_url(bad)


@pytest.mark.usefixtures("telemetry_on")
def test_sync_fetches_only_files_vivi_never_fetched(client, fake):
    connect(client)
    assert client.get("/api/moodle/courses").json() == [{"id": 42, "name": "Sozialpsychologie WS26", "module_id": None}]
    module = client.put("/api/moodle/courses/42", json={"new_name": "Sozialpsychologie"}).json()["module_id"]
    assert module == folder(client, "Sozialpsychologie")

    assert client.post("/api/moodle/sync", json={"module_id": module}).json() == {"neu": 2, "bekannt": 0, "zu_gross": 0, "fehler": 0}
    tree = client.get("/api/tree").json()
    where = {f["name"]: f["folder_id"] for f in tree["files"]}
    assert where["VL01_Einführung.pdf"] == folder(client, "Vorlesungsfolien")  # Forum-Anhang nicht geholt
    assert where["Mallinson 2020.pdf"] == folder(client, "Paper") and len(where) == 2

    # gelöscht bleibt gelöscht; nur die neue Datei kommt
    client.delete(f"/api/files/{next(f['id'] for f in tree['files'] if f['name'] == 'Mallinson 2020.pdf')}")
    fake.files["VL02_Gruppen.pdf"] = b"%PDF neu"
    assert client.post("/api/moodle/sync", json={}).json()["neu"] == 1
    names = {f["name"] for f in client.get("/api/tree").json()["files"]}
    assert names == {"VL01_Einführung.pdf", "VL02_Gruppen.pdf"}
    synced = [e["props"] for e in client.get("/api/events").json() if e["name"] == "moodle_synced"]
    assert sorted(e["neu"] for e in synced) == [1, 2] and all(e["erfolg"] and e["fehler"] == 0 for e in synced)
    # der Token steht nie in der Adresse einer API-Anfrage, nur bei Downloads (so verlangt es Moodle)
    assert all(TOKEN not in str(r.url) for r in fake.requests if "rest/server.php" in r.url.path)


@pytest.mark.usefixtures("telemetry_on")
def test_expired_login_is_a_clear_message(client, fake):
    connect(client)
    client.put("/api/moodle/courses/42", json={"new_name": "Sozialpsychologie"})
    fake.token_ok = False
    r = client.post("/api/moodle/sync", json={})
    assert r.status_code == 400 and "abgelaufen" in r.json()["detail"] and "geheim" not in r.json()["detail"]
    assert next(e for e in client.get("/api/events").json() if e["name"] == "moodle_synced")["props"]["erfolg"] is False


def test_sync_without_mapping_explains_what_to_do(client, fake):
    connect(client)
    r = client.post("/api/moodle/sync", json={})
    assert r.status_code == 400 and "kein Moodle-Kurs" in r.json()["detail"]


def test_deleting_module_removes_moodle_course_mapping(client, fake, data_dir):
    import shutil

    connect(client)
    old_mod = client.put("/api/moodle/courses/42", json={"new_name": "Sozialpsychologie"}).json()["module_id"]
    client.delete(f"/api/folders/{old_mod}")
    new_mod = client.post("/api/folders", json={"name": "Jura"}).json()["id"]
    assert new_mod == old_mod  # SQLite vergibt die freie ID neu: der Kurs darf trotzdem nicht in Jura landen
    r = client.post("/api/moodle/sync", json={})
    assert r.status_code == 400 and "kein Moodle-Kurs" in r.json()["detail"]
    assert client.get("/api/tree").json()["files"] == []

    # Ebenso, wenn das Modul im Finder gelöscht und durch ein anderes ersetzt wird (unterschiedliche Dateien = kein Umbenennen)
    client.post("/api/files", data={"folder_id": new_mod}, files=[("files", ("bgb.txt", b"Kaufrecht"))])
    mapped = client.put("/api/moodle/courses/42", json={"module_id": new_mod}).json()["module_id"]
    shutil.rmtree(data_dir / "Module/Jura")
    (data_dir / "Module/BWL").mkdir()
    (data_dir / "Module/BWL/bilanz.txt").write_text("Bilanz")
    client.post("/api/rescan")
    assert folder(client, "BWL") == mapped
    r = client.post("/api/moodle/sync", json={})
    assert r.status_code == 400 and "kein Moodle-Kurs" in r.json()["detail"]

