import os


def tree(c):
    return c.get("/api/tree").json()


def new_module(c, name="Statistik II"):
    r = c.post("/api/folders", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def child(c, parent_id, name):
    return next(f["id"] for f in tree(c)["folders"] if f["parent_id"] == parent_id and f["name"] == name)


def upload(c, folder_id, *items):
    """items: (pfad, inhalt)"""
    return c.post(
        "/api/files",
        data={"folder_id": folder_id, "paths": [p for p, _ in items]},
        files=[("files", ("x", content)) for _, content in items],
    )


def test_new_module_gets_default_folders(client, data_dir):
    mid = new_module(client)
    assert {f["name"] for f in tree(client)["folders"] if f["parent_id"] == mid} == {
        "Vorlesungsfolien",
        "Vorlesungsaufnahmen",
        "Paper",
        "Notizen",
    }
    assert (data_dir / "Module/Statistik II/Paper").is_dir()


def test_rejects_duplicate_and_invalid_names(client):
    new_module(client)
    assert client.post("/api/folders", json={"name": "statistik ii"}).status_code == 409
    for bad in ["", " ", "..", ".versteckt", "a/b", "a\\b", "Was?", "ende."]:
        assert client.post("/api/folders", json={"name": bad}).status_code == 400, bad


def test_folder_upload_creates_structure_and_blocks_traversal(client, data_dir, tmp_path):
    mid = new_module(client)
    r = upload(
        client,
        mid,
        ("Woche 1/Folien.pdf", b"pdf"),
        ("Woche 1/Sub/notiz.txt", b"txt"),
        ("../../boese.txt", b"x"),
        ("/etc/passwd", b"x"),
        ("Woche 1/.DS_Store", b"x"),
        ("Was ist Bindung?.txt", b"x"),
    )
    assert r.status_code == 200, r.text
    base = data_dir / "Module/Statistik II"
    assert (base / "Woche 1/Folien.pdf").read_bytes() == b"pdf"
    assert (base / "Woche 1/Sub/notiz.txt").exists()
    assert (base / "Was ist Bindung_.txt").exists()
    assert (base / "etc/passwd").exists()  # landet harmlos im Modul
    assert not (base / "Woche 1/.DS_Store").exists()
    assert not list(tmp_path.rglob("boese.txt"))
    assert not list(base.rglob("*.part"))


def test_folder_upload_without_target_becomes_module(client, data_dir):
    r = client.post(
        "/api/files",
        data={"paths": ["Statistik II/Folien/VL1.pdf", "Statistik II/b.txt"]},
        files=[("files", ("x", b"1")), ("files", ("x", b"2"))],
    )
    assert r.status_code == 200, r.text
    # zweite Anfrage desselben Ordner-Uploads landet im selben Modul
    r = client.post("/api/files", data={"paths": ["Statistik II/Folien/VL2.pdf"]}, files=[("files", ("x", b"3"))])
    assert r.status_code == 200, r.text
    t = tree(client)
    module = next(f for f in t["folders"] if f["parent_id"] is None)
    assert module["name"] == "Statistik II"
    assert {f["name"] for f in t["folders"] if f["parent_id"] == module["id"]} == {"Folien"}  # keine Standardordner
    assert (data_dir / "Module/Statistik II/Folien/VL2.pdf").read_bytes() == b"3"

    r = client.post("/api/files", data={"paths": ["lose.pdf"]}, files=[("files", ("x", b"4"))])
    assert r.status_code == 400 and "Modul" in r.json()["detail"]


def test_same_name_keeps_both_unless_it_is_the_same_file(client, data_dir):
    paper = child(client, new_module(client), "Paper")
    first = upload(client, paper, ("a.pdf", b"1")).json()["ids"]
    upload(client, paper, ("A.pdf", b"2"))
    assert upload(client, paper, ("a.pdf", b"1")).json()["ids"] == first  # ganzer Ordner noch einmal hineingezogen
    assert sorted(f["name"] for f in tree(client)["files"]) == ["A (2).pdf", "a.pdf"]
    assert not list((data_dir / "Module").rglob("*.part"))


def test_rename_and_move(client, data_dir):
    mid = new_module(client)
    paper, notizen = child(client, mid, "Paper"), child(client, mid, "Notizen")
    fid = upload(client, paper, ("a.txt", b"x")).json()["ids"][0]
    base = data_dir / "Module/Statistik II"

    assert client.patch(f"/api/files/{fid}", json={"folder_id": notizen, "name": "b.txt"}).status_code == 200
    assert (base / "Notizen/b.txt").exists() and not (base / "Paper/a.txt").exists()

    upload(client, paper, ("b.txt", b"y"))
    assert client.patch(f"/api/files/{fid}", json={"folder_id": paper}).status_code == 409
    assert (base / "Paper/b.txt").read_bytes() == b"y"  # nichts überschrieben

    assert client.patch(f"/api/folders/{paper}", json={"name": "paper"}).status_code == 200
    assert "paper" in os.listdir(base)

    sub = client.post("/api/folders", json={"name": "Sub", "parent_id": paper}).json()["id"]
    assert client.patch(f"/api/folders/{paper}", json={"parent_id": sub}).status_code == 400
    assert client.patch(f"/api/folders/{mid}", json={"parent_id": paper}).status_code == 400
    assert client.patch(f"/api/folders/{sub}", json={"parent_id": notizen}).status_code == 200
    assert (base / "Notizen/Sub").is_dir()


def test_delete_goes_to_trash(client, data_dir, tmp_path):
    mid = new_module(client)
    fid = upload(client, child(client, mid, "Paper"), ("a.txt", b"x")).json()["ids"][0]
    assert client.delete(f"/api/files/{fid}").status_code == 200
    assert (tmp_path / "papierkorb/a.txt").exists()
    assert client.delete(f"/api/folders/{mid}").status_code == 200
    assert (tmp_path / "papierkorb/Statistik II/Paper").is_dir()
    assert tree(client) == {"inbox": None, "folders": [], "files": []}


def test_raw_inline_and_download(client):
    mid = new_module(client)
    fid, htm, pdf = upload(
        client, mid, ("Übung.html", b"<script>alert(1)</script>"), ("Alt.htm", b"<img src='https://x.test/b'>"), ("Folien.pdf", b"%PDF"),
    ).json()["ids"]
    r = client.get(f"/api/files/{fid}/raw")
    assert r.content == b"<script>alert(1)</script>"
    expected_html_csp = "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:"
    assert r.headers["content-security-policy"] == expected_html_csp
    assert client.get(f"/api/files/{htm}/raw").headers["content-security-policy"] == expected_html_csp
    assert client.get(f"/api/files/{pdf}/raw").headers["content-security-policy"] == "sandbox"
    assert r.headers["content-disposition"].startswith("inline")
    assert "%C3%9Cbung.html" in client.get(f"/api/files/{fid}/raw?download=1").headers["content-disposition"]


def test_rescan_picks_up_changes_made_outside_the_app(client, data_dir):
    mid = new_module(client)
    paper = child(client, mid, "Paper")
    upload(client, paper, ("weg.txt", b"x"), ("bleibt.txt", b"x"))
    base = data_dir / "Module/Statistik II"
    (base / "Paper/weg.txt").unlink()
    (base / "Extern/Tief").mkdir(parents=True)
    (base / "Extern/Tief/neu.txt").write_text("neu")
    (base / "Extern/.DS_Store").write_text("x")
    (base / "Notizen").rmdir()

    assert client.post("/api/rescan").status_code == 200
    t = tree(client)
    assert child(client, mid, "Paper") == paper  # IDs bleiben stabil
    assert {f["name"] for f in t["folders"]} == {"Statistik II", "Vorlesungsfolien", "Vorlesungsaufnahmen", "Paper", "Extern", "Tief"}
    assert {f["name"] for f in t["files"]} == {"bleibt.txt", "neu.txt"}


def test_rescan_keeps_folders_renamed_in_finder(client, data_dir):
    """Am Modul hängen Karten, Glossar und Chats: Umbenennen im Finder darf es nicht löschen und neu anlegen."""
    mid = new_module(client, "Entwicklung")
    paper = child(client, mid, "Paper")
    upload(client, paper, ("piaget.txt", b"Objektpermanenz"))
    empty = new_module(client, "Methoden")  # ohne Dateien, nur mit eigenen Karten
    for module in (mid, empty):
        assert client.post("/api/cards", json={"front": "F", "back": "B", "module_id": module}).status_code == 200
    client.post("/api/glossary", json={"term": "Assimilation", "definition": "D", "module_id": mid})
    client.post("/api/chats", json={"folder_id": paper})
    base = data_dir / "Module"
    os.rename(base / "Entwicklung", base / "Entwicklungspsychologie")
    os.rename(base / "Entwicklungspsychologie/Paper", base / "Entwicklungspsychologie/paper")  # nur Groß/Klein
    os.rename(base / "Methoden", base / "Methodenlehre")

    assert client.post("/api/rescan").status_code == 200
    assert (child(client, None, "Entwicklungspsychologie"), child(client, mid, "paper")) == (mid, paper)
    assert child(client, None, "Methodenlehre") == empty
    assert len(client.get("/api/cards").json()) == 2
    assert len(client.get("/api/glossary").json()) == 1
    assert client.get("/api/chats").json()[0]["folder_id"] == paper


def test_blocks_foreign_hosts_and_requests_without_app_header(client):
    assert client.post("/api/folders", json={"name": "X"}, headers={"X-Studirag": ""}).status_code == 403
    assert client.get("/api/tree", headers={"host": "evil.example"}).status_code == 400


def test_connection_may_be_used_from_another_thread(tmp_path):
    """FastAPI öffnet die Verbindung in einem Thread und nutzt sie im nächsten (pdf.js: parallele Anfragen)."""
    from concurrent.futures import ThreadPoolExecutor

    from studirag.db import connect

    conn = connect(tmp_path / "x.db")
    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(lambda: conn.execute("SELECT 1").fetchone()[0]).result() == 1


def test_parallel_downloads_of_the_same_file(client):
    from concurrent.futures import ThreadPoolExecutor

    mid = new_module(client)
    fid = upload(client, mid, ("skript.pdf", b"%PDF" + bytes(50_000))).json()["ids"][0]
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: client.get(f"/api/files/{fid}/raw").status_code, range(40)))
    assert set(codes) == {200}
