"""Zusammenfassungen: ganze Datei, verifizierbare Seiten, unterbrochene Teile und geprüfte Notizen."""

import pytest

from conftest import folder, upload
from studirag import jobs, storage, summaries
from studirag.providers import ProviderError
from test_cards import wait_for
from test_jobs import DeferredThread

pytestmark = pytest.mark.usefixtures("paragraphs_as_pages")


class SummaryModel:
    def __init__(self, fail_at=None):
        self.calls = []
        self.fail_at = fail_at

    def __call__(self, settings):
        return self

    def complete_json(self, model, messages, schema):
        assert schema["properties"]["punkte"]["items"]["properties"]["abschnitte"]["items"]["maximum"] == 1
        self.calls.append((model, messages))
        if len(self.calls) == self.fail_at:
            raise ProviderError("Test: Antwort abgebrochen")
        letter = "A" if "AAAA" in messages[1]["content"] else "B" if "BBBB" in messages[1]["content"] else "C"
        return {"punkte": [{"text": f"Kernaussage {letter}", "abschnitte": [1]}]}


@pytest.fixture
def corpus(client):
    client.post("/api/folders", json={"name": "Testmodul"})
    upload(client, {"Testmodul/Paper/paper.txt": "\n\n".join(f"Teil {letter}: " + letter * 5000 for letter in "ABC")})
    return client, client.get("/api/tree").json()["files"][0]["id"]


def generate(c, file_id):
    r = c.post("/api/summaries/generate", json={"file_id": file_id})
    assert r.status_code == 200, r.text
    job = wait_for(c, r.json()["id"])
    return c.get(f"/api/jobs/{job['id']}").json()


@pytest.mark.usefixtures("telemetry_on")
def test_summary_processes_every_batch_and_builds_source_labels_in_code(corpus, monkeypatch):
    c, file_id = corpus
    model = SummaryModel()
    monkeypatch.setattr(jobs, "get_provider", model)
    job = generate(c, file_id)
    assert (job["status"], job["total"], job["next_batch"], job["created"]) == ("done", 3, 3, 1)
    assert len(model.calls) == 3
    assert [list(e["props"]) for e in c.get("/api/events").json() if e["name"] == "summary_generated"] == [["dauer_s"]]
    for n, letter in enumerate("ABC", 1):
        assert f"Kernaussage {letter} (Quelle: paper.txt, S. {n})" in job["result"]
        assert letter * 5000 in model.calls[n - 1][1][1]["content"]
    assert job["result"].index("Kernaussage A") < job["result"].index("Kernaussage B") < job["result"].index("Kernaussage C")
    assert "KI-generiert" in job["result"]
    assert "result" not in c.get("/api/jobs?kind=summary").json()[0]
    assert len(c.get("/api/tree").json()["files"]) == 1  # Noch keine Notiz, erst ein Entwurf.


def test_summary_retry_keeps_completed_parts_instead_of_generating_them_twice(corpus, monkeypatch):
    c, file_id = corpus
    model = SummaryModel(fail_at=2)
    monkeypatch.setattr(jobs, "get_provider", model)
    job = generate(c, file_id)
    assert job["status"] == "error" and job["next_batch"] == 1 and job["result"] is None
    second = SummaryModel()
    monkeypatch.setattr(jobs, "get_provider", second)
    assert c.post(f"/api/jobs/{job['id']}/retry").status_code == 200
    assert wait_for(c, job["id"])["status"] == "done"
    saved = c.get(f"/api/jobs/{job['id']}").json()
    assert len(second.calls) == 2 and "AAAA" not in second.calls[0][1][1]["content"]
    assert saved["result"].count("Kernaussage A") == 1 and saved["result"].count("Kernaussage B") == 1


@pytest.mark.parametrize("size", [100, 5000])
def test_bibliography_is_identified_without_inventing_findings_from_titles(corpus, monkeypatch, size):
    c, file_id = corpus
    # wie Docling: Überschriften vorn, dann je Zeile eine Literaturangabe (Fortsetzung mit „…“)
    references = "\n".join(f"{n}. Muster A, Beispiel B (2019) Literaturtitel. J Psychol 3: 1-9." for n in range(1, size // 60 + 2))
    chunks = [
        {"page": 1, "heading": "Befunde", "text": "AAAA" * (size // 4)},
        {"page": 2, "heading": "Kapitel › REFERENCES", "text": f"Kapitel\nREFERENCES\n…{references}"},
    ]
    monkeypatch.setattr(c.app.state.index, "file_chunks", lambda _: chunks)
    model = SummaryModel()
    monkeypatch.setattr(jobs, "get_provider", model)
    job = generate(c, file_id)
    assert job["status"] == "done" and job["next_batch"] == job["total"]
    assert len(model.calls) == 1
    assert "Literaturtitel" not in model.calls[0][1][1]["content"]
    assert "Kernaussage A (Quelle: paper.txt, S. 1)" in job["result"]
    assert "Literaturverzeichnis: nicht als Lerninhalt zusammengefasst. (Quelle: paper.txt, S. 2)" in job["result"]


def test_discussion_text_under_a_references_heading_is_still_summarized(corpus, monkeypatch):
    """Nachgestellt aus Salti 2014 (PLOS, Testdaten): Docling hängt im Zweispaltensatz Diskussion unter „References“."""
    c, file_id = corpus
    discussion = ("Moreover, our criterion of correct memory performance was more prone to target episodic memory "
                  "of the whole choice episode than item familiarity, t(35) = 2.47, p = 0.02. ") * 6
    chunks = [
        {"page": 7, "heading": "References", "text": f"References\n1. Festinger L (1957) A theory of cognitive dissonance. Stanford Univ Pr.\n{discussion}"},
        {"page": 7, "heading": "References", "text": "References\n…Additionally, the use of physiological measures could be useful. " + discussion},
    ]
    monkeypatch.setattr(c.app.state.index, "file_chunks", lambda _: chunks)
    sent = []

    class Model(SummaryModel):
        def complete_json(self, model, messages, schema):
            sent.append(messages[1]["content"])
            return {"punkte": [{"text": "Kernaussage Diskussion", "abschnitte": [1, 2]}]}

    monkeypatch.setattr(jobs, "get_provider", Model())
    job = generate(c, file_id)
    assert job["status"] == "done", job["error"]
    assert len(sent) == 1 and "episodic memory" in sent[0] and "physiological measures" in sent[0]
    assert "Literaturverzeichnis" not in job["result"]
    assert "Kernaussage Diskussion (Quelle: paper.txt, S. 7)" in job["result"]


@pytest.mark.parametrize("text, expected", [
    ("References\n12. Leyh R, Heinisch C (2016) Attachment. PLoS ONE 11: e0157.\n…doi: 10.1371/journal.pone.0157", True),
    ("Literaturverzeichnis\nBowlby, J. (1969). Attachment and loss. Basic Books.", True),
    ("References\n…Additionally, the use of physiological measures or functional brain imaging could be useful. " * 3, False),
    ("References", False),  # nur die Überschrift: nichts zu überspringen
])
def test_bibliography_detection_needs_reference_lines(text, expected):
    heading = text.split("\n")[0]
    assert summaries.is_bibliography({"page": 1, "heading": heading, "text": text}) is expected
    assert summaries.is_bibliography({"page": 1, "heading": "Discussion", "text": text}) is False


def test_part_count_is_shown_before_starting(corpus):
    c, file_id = corpus
    assert c.get(f"/api/summaries/parts/{file_id}").json() == {"parts": 3}


@pytest.mark.parametrize("reply", [
    {}, {"punkte": []}, {"punkte": [None]}, {"punkte": [{"text": "", "abschnitte": [1]}]},
    {"punkte": [{"text": "Behauptung", "abschnitte": []}]},
    {"punkte": [{"text": "Behauptung", "abschnitte": [0]}]},
    {"punkte": [{"text": "Behauptung", "abschnitte": [2]}]},
    {"punkte": [{"text": "Behauptung", "abschnitte": [True]}]},
    {"punkte": [{"text": "中文", "abschnitte": [1]}]},
])
def test_unusable_or_invented_references_are_rejected(reply):
    with pytest.raises(ProviderError):
        summaries.render_points(reply, [{"page": 17, "heading": "Ergebnis", "text": "Test"}], "paper.pdf")


def test_presentation_and_unpaged_sources_use_the_correct_units():
    reply = {"punkte": [{"text": "Eine Kernaussage", "abschnitte": [1, 1]}]}
    assert summaries.render_points(reply, [{"page": 4, "heading": "", "text": "Test"}], "folien.pptx").count("Folie 4") == 1
    assert "Abschnitt „Befunde“" in summaries.render_points(reply, [{"page": None, "heading": "Kapitel › Befunde", "text": "Test"}], "notiz.md")


def test_reviewed_summary_is_saved_once_and_indexed_only_after_done(corpus, monkeypatch, data_dir):
    c, file_id = corpus
    monkeypatch.setattr(jobs, "get_provider", SummaryModel())
    job = generate(c, file_id)
    edited = job["result"].replace("Kernaussage A", "Geprüfte Kernaussage A")
    payload = {"title": "Mein Lernzettel", "text": edited}
    first = c.post(f"/api/summaries/{job['id']}/note", json=payload)
    assert first.status_code == 200, first.text
    note = first.json()
    second = c.post(f"/api/summaries/{job['id']}/note", json={**payload, "text": "Darf die Notiz nicht überschreiben"})
    assert second.json() == note
    assert (data_dir / "Module/Testmodul/Notizen/Mein Lernzettel.md").read_text() == edited
    assert len(c.get("/api/tree").json()["files"]) == 2
    assert c.app.state.index.count(note["id"]) == 0
    saved_job = c.get(f"/api/jobs/{job['id']}").json()
    assert saved_job["note_id"] == note["id"] and saved_job["note_name"] == "Mein Lernzettel.md"
    c.put(f"/api/files/{note['id']}/text", json={"text": edited, "done": True})
    c.app.state.indexer.drain()
    assert c.app.state.index.count(note["id"]) > 0


def test_failed_note_write_rolls_back_the_note_association_and_can_be_retried(corpus, monkeypatch, data_dir):
    c, file_id = corpus
    monkeypatch.setattr(jobs, "get_provider", SummaryModel())
    job = generate(c, file_id)
    replace = storage.os.replace
    def broken(*args):
        raise OSError("Test: voller Datenträger")
    monkeypatch.setattr(storage.os, "replace", broken)
    with pytest.raises(OSError):
        c.post(f"/api/summaries/{job['id']}/note", json={"title": "Lernzettel", "text": job["result"]})
    assert c.get(f"/api/jobs/{job['id']}").json()["note_id"] is None
    assert len(c.get("/api/tree").json()["files"]) == 1
    assert not list(data_dir.rglob("*.part"))
    monkeypatch.setattr(storage.os, "replace", replace)
    assert c.post(f"/api/summaries/{job['id']}/note", json={"title": "Lernzettel", "text": job["result"]}).status_code == 200


def test_unfinished_summary_cannot_be_saved(corpus, monkeypatch):
    c, file_id = corpus
    monkeypatch.setattr(jobs, "Thread", DeferredThread)
    job = c.post("/api/summaries/generate", json={"file_id": file_id}).json()
    assert c.post(f"/api/summaries/{job['id']}/note", json={"title": "Lernzettel", "text": "Unvollständig"}).status_code == 409


def test_deleted_source_can_still_leave_a_reviewable_completed_draft(corpus, monkeypatch):
    c, file_id = corpus
    monkeypatch.setattr(jobs, "get_provider", SummaryModel())
    job = generate(c, file_id)
    c.delete(f"/api/files/{file_id}")
    assert c.get(f"/api/jobs/{job['id']}").json()["file_id"] is None
    assert c.post(f"/api/summaries/{job['id']}/note", json={"title": "Lernzettel", "text": job["result"]}).status_code == 200
    c.delete(f"/api/folders/{folder(c, 'Testmodul')}")
    assert c.get(f"/api/jobs/{job['id']}").status_code == 404


def test_summary_of_local_file_asks_before_saving_into_shared_notes_folder(client, monkeypatch):
    from studirag.db import connect
    from studirag.search import search
    from studirag.storage import Store

    mid = client.post("/api/folders", json={"name": "Testmodul"}).json()["id"]
    klausuren = client.post("/api/folders", json={"name": "Klausuren", "parent_id": mid}).json()["id"]
    client.patch(f"/api/folders/{mid}", json={"freigabe": ["anthropic"]})
    client.patch(f"/api/folders/{klausuren}", json={"freigabe": []})
    upload(client, {"Testmodul/Klausuren/klausur.txt": "Teil A: " + "AAAA" * 500})
    src_id = next(f["id"] for f in client.get("/api/tree").json()["files"] if f["name"] == "klausur.txt")

    monkeypatch.setattr(jobs, "get_provider", SummaryModel())
    job = generate(client, src_id)
    payload = {"title": "Klausurzusammenfassung", "text": job["result"]}

    # Ohne Bestätigung verweigert, weil „Notizen“ für Claude freigegeben ist und „Klausuren“ nicht
    unconfirmed = client.post(f"/api/summaries/{job['id']}/note", json=payload)
    assert unconfirmed.status_code == 409
    assert "Claude" in unconfirmed.json()["detail"] and "Notizen" in unconfirmed.json()["detail"]
    assert client.get(f"/api/jobs/{job['id']}").json()["note_id"] is None

    conn = connect(client.app.state.db_path)
    try:
        store = Store(conn, client.app.state.modules_dir)
        assert src_id not in store.shared_file_ids("anthropic")
        assert search(store, client.app.state.index, client.app.state.embed, "Kernaussage", None, 20, anbieter="anthropic") == []
    finally:
        conn.close()

    # Mit ausdrücklicher Bestätigung wird gespeichert
    confirmed = client.post(f"/api/summaries/{job['id']}/note", json={**payload, "confirm_share": True})
    assert confirmed.status_code == 200, confirmed.text
    note = confirmed.json()
    client.put(f"/api/files/{note['id']}/text", json={"text": job["result"], "done": True})
    client.app.state.indexer.drain()
    conn = connect(client.app.state.db_path)
    try:
        hits = search(Store(conn, client.app.state.modules_dir), client.app.state.index, client.app.state.embed,
                      "Kernaussage", None, 20, anbieter="anthropic")
        assert {h["file_id"] for h in hits} == {note["id"]}
    finally:
        conn.close()

