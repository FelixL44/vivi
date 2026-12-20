"""Ordnerfreigabe pro Cloud-Anbieter (FEL-166): Was nicht freigegeben ist, darf nie in einen Prompt an den Anbieter.

Durchgesetzt wird in search.search (anbieter=…); geprüft wird hier direkt dort, weil der Chat erst mit FEL-171 wählt.
"""

import pytest

from conftest import folder, upload
from studirag.db import connect
from studirag.search import search
from studirag.storage import Store

pytestmark = pytest.mark.usefixtures("paragraphs_as_pages")


@pytest.fixture
def corpus(client):
    upload(
        client,
        {
            "Sozialpsychologie/Notizen/bystander.txt": "Darley und Latané beschreiben Verantwortungsdiffusion",
            "Sozialpsychologie/Klausuren/altklausur.txt": "Altklausur Frage zu Verantwortungsdiffusion und Gehorsam",
            "Sozialpsychologie/Paper/Studie/milgram.txt": "Milgram untersuchte Gehorsam gegenüber Autoritäten",
            "Entwicklungspsychologie/Skript/piaget.txt": "Äquilibration verbindet Assimilation und Akkommodation",
        },
    )
    return client


def files(c, anbieter, folder_id=None, file_ids=None):
    """Dateinamen, die die Suche für diesen Anbieter überhaupt liefern kann."""
    app = c.app
    conn = connect(app.state.db_path)
    try:
        hits = search(Store(conn, app.state.modules_dir), app.state.index, app.state.embed,
                      "Verantwortungsdiffusion Gehorsam Milgram Äquilibration", folder_id, 20, file_ids, anbieter=anbieter)
    finally:
        conn.close()
    return {h["file"] for h in hits}


def share(c, name, anbieter):
    r = c.patch(f"/api/folders/{folder(c, name)}", json={"freigabe": anbieter})
    assert r.status_code == 200, r.text


ALL = {"bystander.txt", "altklausur.txt", "milgram.txt", "piaget.txt"}


def test_nothing_is_shared_by_default_and_local_search_is_unchanged(corpus):
    assert files(corpus, None) == ALL
    assert files(corpus, "anthropic") == set()
    assert files(corpus, "anthropic", folder(corpus, "Sozialpsychologie")) == set()


def test_shared_module_includes_subfolders_and_nothing_else(corpus):
    share(corpus, "Sozialpsychologie", ["anthropic"])
    soz = {"bystander.txt", "altklausur.txt", "milgram.txt"}
    assert files(corpus, "anthropic") == soz  # ohne Bereich: nur Freigegebenes, nicht alles
    assert files(corpus, "anthropic", folder(corpus, "Entwicklungspsychologie")) == set()
    assert files(corpus, "mistral") == set()  # anderer Anbieter sieht nichts


def test_subfolder_setting_wins_over_module(corpus):
    share(corpus, "Sozialpsychologie", ["anthropic", "mistral"])
    share(corpus, "Klausuren", [])  # ausdrücklich nur lokal
    share(corpus, "Paper", ["mistral"])  # gilt auch für Paper/Studie
    assert files(corpus, "anthropic") == {"bystander.txt"}
    assert files(corpus, "mistral") == {"bystander.txt", "milgram.txt"}

    share(corpus, "Klausuren", None)  # zurück auf „wie Modul“
    assert files(corpus, "anthropic") == {"bystander.txt", "altklausur.txt"}


def test_moved_file_takes_the_freigabe_of_its_new_folder(corpus):
    share(corpus, "Sozialpsychologie", ["anthropic"])
    share(corpus, "Klausuren", [])
    milgram = next(f["id"] for f in corpus.get("/api/tree").json()["files"] if f["name"] == "milgram.txt")
    assert corpus.patch(f"/api/files/{milgram}", json={"folder_id": folder(corpus, "Klausuren")}).status_code == 200
    assert "milgram.txt" not in files(corpus, "anthropic")


def test_selected_files_never_widen_the_freigabe(corpus):
    """Notebook-Chat: ausgewählte Dateien ∩ Freigabe."""
    share(corpus, "Notizen", ["anthropic"])
    ids = [f["id"] for f in corpus.get("/api/tree").json()["files"]]
    assert files(corpus, "anthropic", file_ids=ids) == {"bystander.txt"}


def test_api_shows_freigabe_and_rejects_unknown_anbieter(corpus):
    share(corpus, "Sozialpsychologie", ["mistral", "anthropic", "mistral"])
    folders = {f["name"]: f["freigabe"] for f in corpus.get("/api/tree").json()["folders"]}
    assert folders["Sozialpsychologie"] == ["anthropic", "mistral"] and folders["Notizen"] is None
    assert corpus.get("/api/settings").json()["anbieter"]["mistral"] == "Mistral (EU)"

    r = corpus.patch(f"/api/folders/{folder(corpus, 'Notizen')}", json={"freigabe": ["openai-usa"]})
    assert r.status_code == 400
    assert {f["name"]: f["freigabe"] for f in corpus.get("/api/tree").json()["folders"]}["Notizen"] is None


def test_inbox_cannot_be_shared(corpus, data_dir):
    import os

    inbox = corpus.post("/api/inbox").json()["id"]
    assert corpus.patch(f"/api/folders/{inbox}", json={"freigabe": ["anthropic"]}).status_code == 400
    sub = corpus.post("/api/folders", json={"name": "Unterordner", "parent_id": inbox}).json()["id"]
    assert corpus.patch(f"/api/folders/{sub}", json={"freigabe": ["anthropic"]}).status_code == 400
    assert corpus.patch(f"/api/folders/{inbox}", json={"name": "Anders"}).status_code == 400

    # Ein freigegebenes Modul darf nicht in „Eingang“ umbenannt werden (behielte sonst seine Freigabe)
    share(corpus, "Sozialpsychologie", ["anthropic"])
    soz = folder(corpus, "Sozialpsychologie")
    assert corpus.patch(f"/api/folders/{soz}", json={"name": "Eingang"}).status_code == 409

    # Auch nach Umbenennen im Finder bleibt der Eingang lokal
    client_no_inbox = corpus
    corpus.delete(f"/api/folders/{inbox}")
    os.rename(data_dir / "Module/Sozialpsychologie", data_dir / "Module/Eingang")
    assert client_no_inbox.post("/api/rescan").status_code == 200
    assert files(corpus, "anthropic") == set()


def test_local_only_folder_stays_local_after_finder_move_or_rename(client, data_dir):
    import os

    mid = client.post("/api/folders", json={"name": "Sozialpsychologie"}).json()["id"]
    klausuren = client.post("/api/folders", json={"name": "Klausuren", "parent_id": mid}).json()["id"]
    geheim = client.post("/api/folders", json={"name": "Geheim", "parent_id": mid}).json()["id"]
    client.patch(f"/api/folders/{mid}", json={"freigabe": ["anthropic"]})
    client.patch(f"/api/folders/{klausuren}", json={"freigabe": []})
    client.patch(f"/api/folders/{geheim}", json={"freigabe": []})
    upload(client, {
        "Sozialpsychologie/Notizen/offen.txt": "Verantwortungsdiffusion in Notizen",
        "Sozialpsychologie/Klausuren/klausur.txt": "Verantwortungsdiffusion in der Altklausur",
    })
    assert files(client, "anthropic") == {"offen.txt"}

    base = data_dir / "Module/Sozialpsychologie"
    # 1. Im Finder in einen freigegebenen Elternordner verschoben
    os.rename(base / "Klausuren", base / "Paper/Klausuren")
    # 2. Leerer „nur lokal“-Ordner im Finder umbenannt und befüllt (kein gemeinsamer Dateiname)
    os.rename(base / "Geheim", base / "Altklausuren")
    (base / "Altklausuren/neu.txt").write_text("Verantwortungsdiffusion in neuer Klausur")

    assert client.post("/api/rescan").status_code == 200
    client.app.state.indexer.drain()
    assert files(client, "anthropic") == {"offen.txt"}

