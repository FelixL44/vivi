"""Warteschlange, Status und Index-Pflege. Docling ist hier durch eine Attrappe ersetzt (schnell)."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from concurrent.futures.process import BrokenProcessPool

import pytest

from studirag import indexing
from studirag.db import MIGRATIONS, connect, migrate
from studirag.providers import EmbedderUnavailable


@pytest.fixture
def parsed(monkeypatch):
    """Ersetzt Docling: liefert zwei Chunks und zählt die Aufrufe."""
    calls = []

    def fake(path, sha, cache_dir):
        calls.append(path)
        return [{"page": 1, "heading": "", "text": f"Inhalt von {path}"}, {"page": 2, "heading": "", "text": "Seite 2"}]

    monkeypatch.setattr(indexing, "process_document", fake)
    return calls


def module_with_files(c, *names):
    mid = c.post("/api/folders", json={"name": "Statistik II"}).json()["id"]
    r = c.post("/api/files", data={"folder_id": mid, "paths": list(names)}, files=[("files", ("x", n.encode())) for n in names])
    return mid, r.json()["ids"]


def files(c):
    return {f["name"]: f for f in c.get("/api/tree").json()["files"]}


def drain(c):
    return c.app.state.indexer.drain()


def test_new_files_are_indexed_and_other_formats_marked(client, parsed):
    _, (txt, sav) = module_with_files(client, "notiz.txt", "daten.sav")
    assert files(client)["notiz.txt"]["status"] == "pending"
    assert files(client)["daten.sav"]["status"] == "unsupported"

    assert drain(client) == 1
    assert files(client)["notiz.txt"]["status"] == "done"
    assert client.app.state.index.count(txt) == 2
    status = client.get("/api/status").json()
    assert status["pull"]["running"] is False  # Modelle laden (onboarding.auto_pull)
    assert {k: v for k, v in status.items() if k != "pull"} == {"counts": {"done": 1, "unsupported": 1}, "problem": None, "transcribing": None}


def test_delete_removes_chunks_also_for_whole_folders(client, parsed):
    mid, (a, b) = module_with_files(client, "a.txt", "Sub/b.txt")
    drain(client)
    index = client.app.state.index
    assert index.count() == 4

    client.delete(f"/api/files/{a}")
    assert index.count(a) == 0 and index.count(b) == 2
    sub = next(f["id"] for f in client.get("/api/tree").json()["folders"] if f["name"] == "Sub")
    client.delete(f"/api/folders/{sub}")  # Datei b fällt per Kaskade weg
    assert index.count() == 0
    conn = connect(client.app.state.db_path)
    assert conn.execute("SELECT COUNT(*) FROM deleted_files").fetchone()[0] == 0


def test_moving_and_renaming_keep_the_index(client, parsed):
    mid, (a,) = module_with_files(client, "a.txt")
    drain(client)
    paper = next(f["id"] for f in client.get("/api/tree").json()["folders"] if f["name"] == "Paper")
    client.patch(f"/api/files/{a}", json={"folder_id": paper, "name": "b.txt"})
    assert files(client)["b.txt"]["status"] == "done"
    assert drain(client) == 0 and len(parsed) == 1


def test_files_moved_in_finder_keep_their_index(client, parsed, data_dir):
    _, (a,) = module_with_files(client, "a.txt")
    drain(client)
    base = data_dir / "Module/Statistik II"
    os.rename(base / "a.txt", base / "Paper/Neu.txt")
    client.post("/api/rescan")
    f = files(client)["Neu.txt"]
    assert (f["id"], f["status"]) == (a, "done")
    assert drain(client) == 0 and len(parsed) == 1 and client.app.state.index.count(a) == 2


def test_changing_extension_changes_status(client, parsed):
    _, (a,) = module_with_files(client, "notiz")  # ohne Endung
    assert files(client)["notiz"]["status"] == "unsupported"
    client.patch(f"/api/files/{a}", json={"name": "notiz.txt"})
    assert files(client)["notiz.txt"]["status"] == "pending"


def test_only_changed_content_is_reindexed(client, parsed, data_dir):
    module_with_files(client, "a.txt")
    drain(client)
    path = data_dir / "Module/Statistik II/a.txt"

    os.utime(path, (1, 1))  # nur Datum geändert, Inhalt gleich
    client.post("/api/rescan")
    assert files(client)["a.txt"]["status"] == "done"

    path.write_text("neuer Inhalt")
    client.post("/api/rescan")
    assert files(client)["a.txt"]["status"] == "pending"
    drain(client)
    assert files(client)["a.txt"]["status"] == "done" and len(parsed) == 2


def test_ollama_down_pauses_instead_of_failing(client, parsed):
    module_with_files(client, "a.txt", "b.txt")
    indexer = client.app.state.indexer
    real_embed = indexer.embed

    def down(texts):
        raise EmbedderUnavailable("Ollama ist nicht erreichbar.")

    indexer.embed = down
    assert drain(client) == 0
    assert {f["status"] for f in files(client).values()} == {"pending"}
    assert client.get("/api/status").json()["problem"] == "Ollama ist nicht erreichbar."

    indexer.embed = real_embed
    assert drain(client) == 2
    assert client.get("/api/status").json()["problem"] is None


def test_errors_are_shown_and_can_be_retried(client, monkeypatch):
    def broken(path, sha, cache_dir):
        raise indexing.IndexingError("Die Datei konnte nicht gelesen werden.")

    monkeypatch.setattr(indexing, "process_document", broken)
    _, (a,) = module_with_files(client, "kaputt.pdf")
    drain(client)
    assert files(client)["kaputt.pdf"]["error"] == "Die Datei konnte nicht gelesen werden."

    client.post(f"/api/files/{a}/retry")
    assert files(client)["kaputt.pdf"]["status"] == "pending"
    assert files(client)["kaputt.pdf"]["error"] is None


def test_crashed_reader_marks_file_and_restarts(client, monkeypatch):
    def crash(path, sha, cache_dir):
        raise BrokenProcessPool()

    monkeypatch.setattr(indexing, "process_document", crash)
    module_with_files(client, "riesig.pdf")
    drain(client)
    assert "abgestürzt" in files(client)["riesig.pdf"]["error"]
    assert client.app.state.indexer._executor is None  # nächster Versuch mit frischem Kindprozess


def test_file_deleted_while_processing_leaves_no_chunks(client, monkeypatch):
    def delete_meanwhile(path, sha, cache_dir):
        conn = connect(client.app.state.db_path)
        with conn:
            conn.execute("DELETE FROM files")
        return [{"page": 1, "heading": "", "text": "x"}]

    monkeypatch.setattr(indexing, "process_document", delete_meanwhile)
    _, (a,) = module_with_files(client, "a.txt")
    drain(client)
    assert client.app.state.index.count(a) == 0


def test_restart_resumes_interrupted_files(client, parsed):
    module_with_files(client, "a.txt")
    conn = connect(client.app.state.db_path)
    with conn:
        conn.execute("UPDATE files SET status = 'processing'")
    indexer = client.app.state.indexer
    indexer.start()  # setzt hängengebliebene Dateien zurück und arbeitet sie im Hintergrund ab
    indexer.stop()
    assert files(client)["a.txt"]["status"] in ("pending", "done")


def test_quitting_while_reading_is_not_a_file_error(client, monkeypatch):
    """stop() beendet den Leseprozess: Bis 1.0.6 bekam die Datei dauerhaft „Fehler“ und fehlte dann in der Suche."""
    indexer = client.app.state.indexer

    def killed_by_stop(path, sha, cache_dir):
        indexer._stop.set()
        raise BrokenProcessPool()

    monkeypatch.setattr(indexing, "process_document", killed_by_stop)
    module_with_files(client, "a.pdf")
    drain(client)
    assert files(client)["a.pdf"]["status"] == "processing" and files(client)["a.pdf"]["error"] is None  # start() → pending


def test_update_reads_files_again_that_failed_only_because_vivi_was_closed(tmp_path):
    conn = connect(tmp_path / "alt.db")
    before = next(i for i, sql in enumerate(MIGRATIONS) if "Beim Lesen ist das Programm" in sql)
    for number, sql in enumerate(MIGRATIONS[:before], start=1):
        conn.executescript(f"{sql}; PRAGMA user_version = {number};")
    conn.executescript("""INSERT INTO folders (id, name) VALUES (1, 'M');
        INSERT INTO files (folder_id, name, size, mtime, status, error) VALUES
        (1, 'beendet.pdf', 1, 1, 'error', 'Beim Lesen ist das Programm abgestürzt, vermutlich zu wenig Arbeitsspeicher.'),
        (1, 'leer.pdf', 1, 1, 'error', 'Kein Text gefunden.');""")
    migrate(conn)
    assert {r["name"]: r["status"] for r in conn.execute("SELECT name, status FROM files")} == {"beendet.pdf": "pending", "leer.pdf": "error"}


def test_files_of_the_last_asked_area_are_read_first(client, parsed):
    _, ids = module_with_files(client, "a.txt", "b.txt", "c.txt")
    client.app.state.indexer.first = [ids[2]]
    drain(client)
    assert [p.rsplit("/", 1)[-1] for p in parsed] == ["c.txt", "a.txt", "b.txt"]


# --- Vorlesungsaufnahmen ------------------------------------------------------


class FakeWhisper:
    """Wie faster_whisper.WhisperModel: transcribe → (Segmente als Generator, Info mit Dauer)."""

    def __init__(self, segments, duration=150.0):
        self.segments, self.duration = segments, duration

    def transcribe(self, path, **options):
        return (SimpleNamespace(start=s, end=e, text=t) for s, e, t in self.segments), SimpleNamespace(duration=self.duration)


def test_recording_becomes_markdown_with_a_heading_per_minute(monkeypatch, tmp_path):
    monkeypatch.setattr(indexing, "_whisper", FakeWhisper([(0, 20, " Guten Morgen."), (30, 50, "Heute: Bindung."), (65, 70, " "), (70, 150, "Cortisol steigt.")]))
    progress = tmp_path / "x.progress"
    text = indexing.transcribe(tmp_path / "VL04.m4a", progress)
    assert text == "# VL04\n\n## Zeit 00:00:00\n\nGuten Morgen. Heute: Bindung.\n\n## Zeit 00:01:00\n\nCortisol steigt.\n"
    assert json.loads(progress.read_text()) == {"anteil": 1, "wartet_s": None}


def test_recording_without_speech_or_unreadable_is_an_error(monkeypatch, tmp_path):
    monkeypatch.setattr(indexing, "_whisper", FakeWhisper([(0, 5, " ")]))
    with pytest.raises(indexing.IndexingError, match="keine Sprache"):
        indexing.transcribe(tmp_path / "leer.m4a", tmp_path / "p")

    class Broken:
        def transcribe(self, path, **options):
            raise ValueError("kein Audio")

    monkeypatch.setattr(indexing, "_whisper", Broken())
    with pytest.raises(indexing.IndexingError, match="keine Tonspur"):
        indexing.transcribe(tmp_path / "kaputt.mp4", tmp_path / "p")


def test_recordings_wait_behind_other_files_and_show_progress(client, monkeypatch):
    order, seen = [], []

    def fake(path, sha, cache_dir):
        order.append(Path(path).name)
        if path.endswith(".m4a"):
            Path(cache_dir).mkdir(parents=True, exist_ok=True)
            (Path(cache_dir) / f"{sha}.progress").write_text('{"anteil": 0.5, "wartet_s": null}')
            seen.append(client.get("/api/status").json()["transcribing"])
        return [{"page": 1, "heading": "Zeit 00:00:00", "text": "x"}]

    monkeypatch.setattr(indexing, "process_document", fake)
    module_with_files(client, "VL04.m4a", "folien.pdf")
    assert files(client)["VL04.m4a"]["status"] == "pending"
    drain(client)
    assert order == ["folien.pdf", "VL04.m4a"]  # Folien warten nicht auf die lange Transkription
    (status,) = seen
    assert status["name"] == "VL04.m4a" and status["anteil"] == 0.5 and status["rest_s"] >= 0
    assert client.get("/api/status").json()["transcribing"] is None
    assert not list(client.app.state.cache_dir.glob("*.progress"))


def test_recording_labels_show_the_time():
    from studirag.search import label

    assert label("VL04.m4a", 1, "Zeit 00:00:00") == "VL04.m4a, ab 0:00"
    assert label("VL04.m4a", 13, "Zeit 00:12:00") == "VL04.m4a, ab 12:00"
    assert label("VL04.mp4", 76, "Zeit 01:15:00") == "VL04.mp4, ab 1:15:00"


# --- Chat: Frage einsprechen, Datei anhängen ------------------------------------


@pytest.mark.usefixtures("telemetry_on")
def test_spoken_question_is_transcribed_locally(client, monkeypatch):
    monkeypatch.setattr(indexing, "_whisper", FakeWhisper([(0, 2, " Was ist "), (2, 4, "Objektpermanenz? ")]))
    r = client.post("/api/transcribe", files={"audio": ("frage", b"audio")})
    assert r.json() == {"text": "Was ist Objektpermanenz?"}

    monkeypatch.setattr(indexing, "_whisper", FakeWhisper([(0, 2, " ")]))
    r = client.post("/api/transcribe", files={"audio": ("frage", b"audio")})
    assert r.status_code == 400 and "nichts verstanden" in r.json()["detail"]
    events = [e["props"] for e in client.get("/api/events").json() if e["name"] == "question_dictated"]
    assert sorted(e["erfolg"] for e in events) == [False, True] and all(set(e) == {"erfolg", "dauer_s"} for e in events)


def test_file_from_chat_is_sorted_into_the_module(client):
    mid = client.post("/api/folders", json={"name": "Sozialpsychologie"}).json()["id"]
    r = client.post("/api/files", data={"folder_id": mid, "sort": "true"},
                    files=[("files", ("VL03 Konformität.pptx", b"x")), ("files", ("Mitschrift.md", b"# M"))])
    tree = client.get("/api/tree").json()
    folder = {f["id"]: f["name"] for f in tree["folders"]}
    placed = {f["name"]: folder[f["folder_id"]] for f in tree["files"] if f["id"] in r.json()["ids"]}
    assert placed == {"VL03 Konformität.pptx": "Vorlesungsfolien", "Mitschrift.md": "Notizen"}

    r = client.post("/api/files", data={"sort": "true"}, files=[("files", ("a.pdf", b"x"))])
    assert r.status_code == 400


@pytest.mark.parametrize("new_name, new_bytes", [("B.xyz", b"unbekannt"), ("B.md", b"")])
def test_deleted_file_chunks_are_not_kept_under_reused_file_id(client, monkeypatch, new_name, new_bytes):
    import threading

    from studirag.search import search
    from studirag.storage import Store

    def stub_process(path, sha, cache_dir, **extra):
        text = Path(path).read_text(encoding="utf-8")
        if not text:
            raise indexing.IndexingError("Leer")
        return [{"page": 1, "heading": "", "text": text}]

    monkeypatch.setattr(indexing, "process_document", stub_process)
    mid = client.post("/api/folders", json={"name": "Modul"}).json()["id"]
    klausuren = client.post("/api/folders", json={"name": "Klausuren", "parent_id": mid}).json()["id"]
    paper = next(f["id"] for f in client.get("/api/tree").json()["folders"] if f["parent_id"] == mid and f["name"] == "Paper")
    client.patch(f"/api/folders/{klausuren}", json={"freigabe": []})
    client.patch(f"/api/folders/{paper}", json={"freigabe": ["anthropic"]})

    old_id = client.post("/api/files", data={"folder_id": klausuren}, files=[("files", ("A.md", b"zzqxklausur geheim"))]).json()["ids"][0]
    indexer = client.app.state.indexer
    real_embed = indexer.embed
    in_embed, release = threading.Event(), threading.Event()

    def slow_embed(texts):
        if any("zzqxklausur" in t for t in texts):
            in_embed.set()
            assert release.wait(5)
        return real_embed(texts)

    indexer.embed = slow_embed
    worker = threading.Thread(target=indexer.drain)
    worker.start()
    assert in_embed.wait(5)

    client.delete(f"/api/files/{old_id}")
    new_id = client.post("/api/files", data={"folder_id": paper}, files=[("files", (new_name, new_bytes))]).json()["ids"][0]
    assert new_id == old_id

    release.set()
    worker.join(5)
    indexer.embed = real_embed
    indexer.drain()

    assert client.app.state.index.count(new_id) == 0
    conn = connect(client.app.state.db_path)
    try:
        hits = search(Store(conn, client.app.state.modules_dir), client.app.state.index, real_embed,
                      "zzqxklausur", None, 5, anbieter="anthropic")
        assert hits == []
    finally:
        conn.close()

