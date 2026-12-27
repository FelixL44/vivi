"""Aufnahmen über Groq abschreiben. Groq ist durch eine Attrappe (httpx.MockTransport) ersetzt; die Netzsperre bleibt."""

import json
import wave
from io import BytesIO

import httpx
import numpy as np
import pytest

from studirag import groq, indexing
from studirag.groq import RATE, cut_points

from test_indexing import files, module_with_files


def recording(path, seconds, quiet_at=()):
    """Rauschen als WAV (16 kHz mono), an den Stellen quiet_at je 1 s Stille."""
    rng = np.random.default_rng(0)
    audio = rng.uniform(-0.5, 0.5, seconds * RATE)
    for at in quiet_at:
        audio[at * RATE : (at + 1) * RATE] = 0
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes((audio * 32767).astype(np.int16).tobytes())
    return path


def test_long_recordings_are_cut_in_quiet_places_about_every_ten_minutes():
    audio = np.random.default_rng(0).uniform(-0.5, 0.5, 25 * 60 * RATE).astype(np.float32)
    for at in (605, 1190):  # 10:05 und 19:50
        audio[at * RATE : (at + 1) * RATE] = 0
    assert [round(s / RATE) for s in cut_points(audio)] == [0, 605, 1190]
    assert cut_points(audio[: 10 * 60 * RATE]) == [0]  # bis 10,5 min ein Stück


def test_pieces_are_flac_and_far_below_the_25_mb_limit():
    noise = np.random.default_rng(0).uniform(-1, 1, int(10.5 * 60 * RATE)).astype(np.float32)  # schlimmster Fall
    data = groq.flac(noise)
    assert data[:4] == b"fLaC" and len(data) < 25_000_000


def groq_fake(answers):
    """Attrappe für api.groq.com: liefert die Antworten der Reihe nach, merkt sich die Anfragen."""
    seen = []

    def handle(request):
        seen.append(request)
        status, body, headers = answers[min(len(seen), len(answers)) - 1]
        return httpx.Response(status, json=body, headers=headers)

    return httpx.Client(transport=httpx.MockTransport(handle)), seen


def test_pieces_go_only_to_groq_and_times_are_shifted(tmp_path, monkeypatch):
    path = recording(tmp_path / "Lernen.wav", 12 * 60, quiet_at=[620])
    piece = {"segments": [{"start": 1.5, "text": " Hallo"}]}
    client, seen = groq_fake([(429, {}, {"retry-after": "0"}), (200, piece, {}), (200, piece, {})])
    monkeypatch.setattr(groq.time, "sleep", lambda s: None)
    reports = []

    found = groq.segments(path, lambda share, wait=None: reports.append((share, wait)), "gsk_test", http=client)

    assert found == [(1.5, " Hallo"), (620 + 1.5, " Hallo")]  # zweites Stück beginnt in der Pause bei 10:20
    assert {str(r.url) for r in seen} == {groq.URL}
    assert all(r.headers["authorization"] == "Bearer gsk_test" for r in seen)
    assert b"fLaC" in seen[0].content and b'name="model"' in seen[0].content
    assert (0.0, 1) in reports and reports[-1] == (1.0, None)  # Warten wegen Rate-Limit wird angezeigt


@pytest.mark.parametrize(("status", "message"), [(401, "Schlüssel"), (429, "Limit"), (500, "Fehler 500")])
def test_groq_errors_become_understandable_messages(tmp_path, monkeypatch, status, message):
    path = recording(tmp_path / "a.wav", 5)
    client, _ = groq_fake([(status, {"error": {"message": "/Users/geheim/pfad"}}, {"retry-after": "0"})])
    monkeypatch.setattr(groq, "MAX_WAIT_S", 0)
    with pytest.raises(indexing.IndexingError, match=message) as err:
        groq.segments(path, lambda *a: None, "k", http=client)
    assert "geheim" not in str(err.value)


def test_no_network_is_a_clear_error(tmp_path):
    def offline(request):
        raise httpx.ConnectError("kein Netz")

    with pytest.raises(indexing.IndexingError, match="nicht erreichbar"):
        groq.segments(recording(tmp_path / "a.wav", 5), lambda *a: None, "k", http=httpx.Client(transport=httpx.MockTransport(offline)))


def test_transcript_from_groq_has_the_same_format(tmp_path, monkeypatch):
    monkeypatch.setattr(groq, "segments", lambda path, report, key: [(5, " Erste Minute."), (70, " Zweite.")])
    progress = tmp_path / "p"
    text = indexing.transcribe(tmp_path / "Lernen.m4a", progress, groq_key="k")
    assert text == "# Lernen\n\n## Zeit 00:00:00\n\nErste Minute.\n\n## Zeit 00:01:00\n\nZweite.\n"


# --- Wahl pro Datei ----------------------------------------------------------------


@pytest.mark.usefixtures("telemetry_on")
def test_groq_only_on_explicit_choice_per_recording(client, monkeypatch):
    calls = []

    def fake(path, sha, cache_dir, **extra):
        calls.append(extra)
        return [{"page": 1, "heading": "Zeit 00:00:00", "text": "x"}]

    monkeypatch.setattr(indexing, "process_document", fake)
    _, (lokal, cloud, pdf) = module_with_files(client, "VL.m4a", "Lernen.m4a", "folien.pdf")

    assert client.put(f"/api/files/{cloud}/transcription", json={"groq": True}).status_code == 400  # ohne Schlüssel
    assert client.put("/api/settings", json={"groq_api_key": "gsk_geheim"}).json()["groq_api_key_set"] is True
    assert "gsk_geheim" not in client.get("/api/settings").text
    assert client.put(f"/api/files/{pdf}/transcription", json={"groq": True}).status_code == 400  # keine Aufnahme
    assert client.put(f"/api/files/{cloud}/transcription", json={"groq": True}).status_code == 200
    assert files(client)["Lernen.m4a"]["transcribe_with"] == "groq"

    client.app.state.indexer.drain()
    assert sorted(calls, key=len) == [{}, {}, {"groq_key": "gsk_geheim"}]  # Vorlesung und PDF bleiben lokal
    counted = [e["props"] for e in client.get("/api/events").json() if e["name"] == "recording_transcribed"]
    assert sorted((e["weg"], e["minuten"]) for e in counted) == [("groq", 1), ("lokal", 1)]  # das PDF zählt nicht
    assert client.put(f"/api/files/{cloud}/transcription", json={"groq": False}).status_code == 409  # schon fertig


def test_switching_back_to_local_and_missing_key(client, monkeypatch):
    monkeypatch.setattr(indexing, "process_document", lambda path, sha, cache_dir, **extra: [{"page": 1, "heading": "", "text": json.dumps(extra)}])
    _, (rec,) = module_with_files(client, "Lernen.m4a")
    client.put("/api/settings", json={"groq_api_key": "k"})
    client.put(f"/api/files/{rec}/transcription", json={"groq": True})
    client.put("/api/settings", json={"groq_api_key": ""})  # Schlüssel entfernt
    client.app.state.indexer.drain()
    assert "API-Schlüssel" in files(client)["Lernen.m4a"]["error"]

    assert client.put(f"/api/files/{rec}/transcription", json={"groq": False}).status_code == 200  # doch lokal
    assert files(client)["Lernen.m4a"] | {"error": None} == files(client)["Lernen.m4a"]
    client.app.state.indexer.drain()
    assert files(client)["Lernen.m4a"]["status"] == "done"


def test_status_shows_groq_and_waiting(client, monkeypatch):
    seen = []

    def fake(path, sha, cache_dir, **extra):
        from pathlib import Path

        Path(cache_dir).mkdir(parents=True, exist_ok=True)
        (Path(cache_dir) / f"{sha}.progress").write_text(json.dumps({"anteil": 0.25, "wartet_s": 42}))
        seen.append(client.get("/api/status").json()["transcribing"])
        return [{"page": 1, "heading": "", "text": "x"}]

    monkeypatch.setattr(indexing, "process_document", fake)
    _, (rec,) = module_with_files(client, "Lernen.m4a")
    client.put("/api/settings", json={"groq_api_key": "k"})
    client.put(f"/api/files/{rec}/transcription", json={"groq": True})
    client.app.state.indexer.drain()
    assert seen[0]["groq"] is True and seen[0]["wartet_s"] == 42 and seen[0]["anteil"] == 0.25


def test_flac_round_trip_keeps_length():
    from faster_whisper.audio import decode_audio

    piece = np.random.default_rng(0).uniform(-0.3, 0.3, 3 * RATE).astype(np.float32)
    assert len(decode_audio(BytesIO(groq.flac(piece)), sampling_rate=RATE)) == 3 * RATE


def test_replaced_recording_in_finder_is_not_uploaded_to_groq_again(client, tmp_path, monkeypatch):
    import os
    from pathlib import Path

    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(200, json={"segments": [{"start": 1.0, "text": " Cloud-Text"}]})

    real_client = httpx.Client
    monkeypatch.setattr(groq.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(indexing, "_local_segments", lambda path, report: [(1.0, " Lokal-Text")])

    def fake_process(path, sha, cache_dir, **extra):
        cache = Path(cache_dir) / f"{sha}.json"
        cache.parent.mkdir(parents=True, exist_ok=True)
        if not cache.exists():
            text = indexing.transcribe(Path(path), cache.with_suffix(".progress"), **extra)
            cache.write_text(json.dumps(text))
        return [{"page": 1, "heading": "Zeit 00:00:00", "text": json.loads(cache.read_text())}]

    monkeypatch.setattr(indexing, "process_document", fake_process)
    mid = client.post("/api/folders", json={"name": "Lernrunde"}).json()["id"]
    wav_a = recording(tmp_path / "a.wav", 2).read_bytes()
    rec = client.post("/api/files", data={"folder_id": mid}, files=[("files", ("Aufnahme.wav", wav_a))]).json()["ids"][0]
    client.put("/api/settings", json={"groq_api_key": "gsk_test"})
    assert client.put(f"/api/files/{rec}/transcription", json={"groq": True}).status_code == 200
    client.app.state.indexer.drain()
    assert len(seen) == 1 and files(client)["Aufnahme.wav"]["status"] == "done"

    on_disk = client.app.state.modules_dir / "Lernrunde" / "Aufnahme.wav"
    # Gleicher Inhalt, nur berührt → Cache greift, kein Upload
    os.utime(on_disk, (on_disk.stat().st_atime, on_disk.stat().st_mtime + 10))
    client.post("/api/rescan")
    client.app.state.indexer.drain()
    assert len(seen) == 1

    # Im Finder durch eine andere Aufnahme ersetzt → Zustimmung galt nur für den alten Inhalt
    wav_b = recording(tmp_path / "b.wav", 3).read_bytes()
    on_disk.write_bytes(wav_b)
    os.utime(on_disk, (on_disk.stat().st_atime, on_disk.stat().st_mtime + 20))
    client.post("/api/rescan")
    assert files(client)["Aufnahme.wav"]["transcribe_with"] is None
    client.app.state.indexer.drain()
    assert len(seen) == 1 and files(client)["Aufnahme.wav"]["status"] == "done"

