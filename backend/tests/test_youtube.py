"""YouTube: nur synthetische Untertitel und abgefangene HTTP-Anfragen, nie echte Videos."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from youtube_transcript_api import FetchedTranscript, FetchedTranscriptSnippet

from studirag import storage, youtube
from studirag.db import connect
from studirag.storage import UserError

IDENTIFIER = "TestVideo01"
URL = f"https://www.youtube.com/watch?v={IDENTIFIER}"


def transcript(language="de", generated=False):
    return FetchedTranscript(snippets=[
        FetchedTranscriptSnippet(text="Eine synthetische Einführung &amp; Erklärung.", start=2.5, duration=3),
        FetchedTranscriptSnippet(text="Der erste Befund.", start=25, duration=5),
        FetchedTranscriptSnippet(text="Die Einschränkung folgt später.", start=65, duration=5),
    ], video_id=IDENTIFIER, language="Testsprache", language_code=language, is_generated=generated)


@pytest.mark.parametrize("url", [
    URL, URL + "&t=12&list=abc", f"https://youtu.be/{IDENTIFIER}?si=Test", f"youtu.be/{IDENTIFIER}",
    f"https://m.youtube.com/watch?v={IDENTIFIER}", f"https://www.youtube.com/shorts/{IDENTIFIER}",
    f"https://www.youtube.com/live/{IDENTIFIER}", f"https://www.youtube-nocookie.com/embed/{IDENTIFIER}",
])
def test_video_links_are_canonicalized_to_an_id(url):
    assert youtube.video_id(url) == IDENTIFIER


@pytest.mark.parametrize("url", [
    "https://remote.example/watch?v=TestVideo01", "http://127.0.0.1/watch?v=TestVideo01",
    "https://youtube.com.remote.example/watch?v=TestVideo01", "https://youtube.com@remote.example/watch?v=TestVideo01",
    "https://user:secret@youtube.com/watch?v=TestVideo01", "https://youtube.com:444/watch?v=TestVideo01",
    "https://youtube.com:bad/watch?v=TestVideo01", "https://youtube.com\\@remote.example/watch?v=TestVideo01",
    "file:///tmp/test", "https://youtube.com/playlist?list=abc", "https://youtu.be/short", "",
    URL + "&v=OtherVideo1", URL.replace("TestVideo01", "Test%0AVideo"), "https://[::1",
])
def test_other_or_ambiguous_addresses_are_rejected_without_dns(url, monkeypatch):
    import socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: pytest.fail("Keine DNS-Auflösung erlaubt."))
    with pytest.raises(UserError):
        youtube.video_id(url)


@pytest.fixture
def intercepted(monkeypatch):
    sent = []
    response = SimpleNamespace(status_code=200, close=Mock())
    def request(self, method, url, **kwargs):
        sent.append((self, method, url, kwargs))
        assert self.trust_env is False
        assert kwargs["allow_redirects"] is False and kwargs["timeout"] == (5, 25)
        return response
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.example:8080")
    monkeypatch.setattr(requests.Session, "request", request)
    return sent, response


def test_youtube_requests_ignore_environment_and_do_not_follow_redirects(intercepted):
    sent, response = intercepted
    with youtube.YouTubeSession() as session:
        session.get(URL)
        response.status_code = 307
        with pytest.raises(UserError, match="Weiterleitung"):
            session.post("https://www.youtube.com/youtubei/v1/player", json={"videoId": IDENTIFIER})
    assert len(sent) == 2 and response.close.called


def test_real_transcript_library_uses_only_the_guarded_session(monkeypatch):
    sent = []
    class Adapter(requests.adapters.HTTPAdapter):
        def send(self, request, **kwargs):
            assert not kwargs["proxies"]
            sent.append(request)
            response = requests.Response()
            response.status_code, response.request, response.encoding = 200, request, "utf-8"
            if "/watch?" in request.url:
                body = '"INNERTUBE_API_KEY": "synthetic_key"'
            elif "/youtubei/" in request.url:
                body = json.dumps({"playabilityStatus": {"status": "OK"}, "captions": {"playerCaptionsTracklistRenderer": {
                    "captionTracks": [{"languageCode": "de", "name": {"runs": [{"text": "Deutsch"}]},
                                       "baseUrl": "https://www.youtube.com/api/timedtext?v=" + IDENTIFIER}],
                }}})
            else:
                body = '<transcript><text start="60" dur="5">Synthetische Testaussage.</text></transcript>'
            response._content = body.encode()
            return response
    original = youtube.YouTubeSession.__init__
    def initialize(session):
        original(session)
        session.mount("https://", Adapter())
    monkeypatch.setattr(youtube.YouTubeSession, "__init__", initialize)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    monkeypatch.setenv("NO_PROXY", "")
    result = youtube.fetch_transcript(IDENTIFIER)
    assert len(sent) == 3 and result[0].text == "Synthetische Testaussage." and result[0].start == 60
    assert all(request.url.startswith("https://www.youtube.com/") for request in sent)
    assert json.loads(sent[1].body)["videoId"] == IDENTIFIER


@pytest.mark.parametrize("url", ["https://remote.example/captions", "http://www.youtube.com/captions",
                                  "https://www.youtube.com@remote.example/x", "https://localhost/x",
                                  "https://www.youtube.com:wrong/x", "https://www.youtube.com/x#fragment"])
def test_transcript_urls_are_host_checked_before_any_request(intercepted, url):
    sent, _ = intercepted
    with youtube.YouTubeSession() as session, pytest.raises(UserError):
        session.get(url)
    assert sent == []


def test_language_selection_prefers_german_then_english_and_manual_subtitles(monkeypatch):
    choices = [SimpleNamespace(language_code=lang, is_generated=generated, fetch=Mock(return_value=transcript(lang, generated)))
               for lang, generated in [("fr", False), ("en", False), ("de", True), ("de-DE", False)]]
    class API:
        def __init__(self, http_client):
            assert isinstance(http_client, youtube.YouTubeSession) and http_client.trust_env is False
        def list(self, identifier):
            assert identifier == IDENTIFIER
            return choices
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", API)
    assert youtube.fetch_transcript(IDENTIFIER).language_code == "de-DE"
    assert choices[3].fetch.call_count == 1
    choices[:] = choices[:2]
    assert youtube.fetch_transcript(IDENTIFIER).language_code == "en"
    choices[:] = choices[:1]
    assert youtube.fetch_transcript(IDENTIFIER).language_code == "fr"
    choices.clear()
    with pytest.raises(UserError, match="keine Untertitel"):
        youtube.fetch_transcript(IDENTIFIER)


@pytest.mark.parametrize("error", [youtube.CouldNotRetrieveTranscript(IDENTIFIER), requests.ConnectionError("Private Fehlermeldung")])
def test_upstream_errors_become_fixed_messages_without_details(monkeypatch, error):
    class API:
        def __init__(self, **kwargs):
            pass
        def list(self, identifier):
            raise error
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", API)
    with pytest.raises(UserError) as caught:
        youtube.fetch_transcript(IDENTIFIER)
    assert "Private Fehlermeldung" not in str(caught.value) and IDENTIFIER not in str(caught.value)


@pytest.mark.parametrize("payload", [None, [SimpleNamespace(language_code=None, is_generated=False)]])
def test_malformed_transcript_metadata_is_a_readable_error(monkeypatch, payload):
    class API:
        def __init__(self, **kwargs):
            pass
        def list(self, identifier):
            return payload
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", API)
    with pytest.raises(UserError, match="unlesbare Untertiteldaten"):
        youtube.fetch_transcript(IDENTIFIER)


def test_transcript_preserves_time_ranges_and_original_language():
    text = youtube.transcript_text(IDENTIFIER, "Testvortrag", transcript(generated=True))
    assert "## Zeit 00:00:00" in text and "## Zeit 00:01:00" in text
    assert text.index("Der erste Befund") < text.index("Die Einschränkung")
    assert "& Erklärung" in text and "automatisch erzeugt" in text and URL in text
    assert "de" in text


@pytest.mark.parametrize("start", [-1, float("nan"), float("inf"), "später"])
def test_invalid_timestamps_are_rejected(start):
    data = transcript()
    data.snippets[0].start = start
    with pytest.raises(UserError, match="unlesbare Untertitel"):
        youtube.transcript_text(IDENTIFIER, "Test", data)


def test_empty_and_oversized_transcripts_are_rejected():
    data = transcript()
    data.snippets = []
    with pytest.raises(UserError, match="keinen Text"):
        youtube.transcript_text(IDENTIFIER, "Test", data)
    data.snippets = [FetchedTranscriptSnippet(text="X" * 2_000_001, start=0, duration=1)]
    with pytest.raises(UserError, match="zu lang"):
        youtube.transcript_text(IDENTIFIER, "Test", data)


@pytest.fixture
def notebook(client):
    module = client.post("/api/folders", json={"name": "Testmodul"}).json()["id"]
    book = client.post("/api/notebooks", json={"module_id": module, "name": "Vorträge"}).json()
    return client, book


@pytest.mark.usefixtures("paragraphs_as_pages")
def test_import_saves_and_indexes_a_local_file_and_reuses_it_across_notebooks(notebook, monkeypatch, data_dir):
    c, book = notebook
    fetch = Mock(return_value=transcript())
    monkeypatch.setattr(youtube, "fetch_transcript", fetch)
    first = c.post(f"/api/notebooks/{book['id']}/youtube", json={"url": URL, "title": "Testvortrag"})
    assert first.status_code == 200, first.text
    file = first.json()
    assert file["reused"] is False and fetch.call_count == 1
    content = (data_dir / "Module/Testmodul" / file["name"]).read_text()
    assert URL in content and "Zeit 00:01:00" in content
    c.app.state.indexer.drain()
    assert c.app.state.index.count(file["id"]) > 0
    second = c.post("/api/notebooks", json={"module_id": book["module_id"], "name": "Prüfung"}).json()
    again = c.post(f"/api/notebooks/{second['id']}/youtube", json={"url": f"https://youtu.be/{IDENTIFIER}?t=30"}).json()
    assert again["id"] == file["id"] and again["reused"] is True and fetch.call_count == 1
    assert len(c.get("/api/tree").json()["files"]) == 1
    linked = c.get(f"/api/notebooks/{second['id']}").json()["files"][0]
    assert linked["source_url"] == URL and linked["role"] == "source"
    c.patch(f"/api/files/{file['id']}", json={"name": "Umbenannt.md"})
    assert c.post(f"/api/notebooks/{book['id']}/youtube", json={"url": URL}).json()["name"] == "Umbenannt.md"


def test_rejected_links_and_archived_notebooks_never_fetch(notebook, monkeypatch):
    c, book = notebook
    monkeypatch.setattr(youtube, "fetch_transcript", lambda _: pytest.fail("Kein Abruf erlaubt."))
    assert c.post(f"/api/notebooks/{book['id']}/youtube", json={"url": "https://remote.example"}).status_code == 400
    c.patch(f"/api/notebooks/{book['id']}", json={"archived": True})
    assert c.post(f"/api/notebooks/{book['id']}/youtube", json={"url": URL}).status_code == 409


def test_failed_file_write_rolls_back_source_url_and_notebook_link(notebook, monkeypatch, data_dir):
    c, book = notebook
    monkeypatch.setattr(youtube, "fetch_transcript", lambda _: transcript())
    def fail(*args):
        raise OSError("Test: Datenträger voll")
    monkeypatch.setattr(storage.os, "replace", fail)
    with pytest.raises(OSError):
        c.post(f"/api/notebooks/{book['id']}/youtube", json={"url": URL})
    assert c.get(f"/api/notebooks/{book['id']}").json()["files"] == []
    assert c.get("/api/tree").json()["files"] == []
    assert not list(data_dir.rglob("*.part"))


@pytest.mark.usefixtures("telemetry_on", "paragraphs_as_pages")
def test_notebook_and_youtube_content_never_enter_telemetry(client, monkeypatch):
    c = client
    module = c.post("/api/folders", json={"name": "Testmodul"}).json()["id"]
    book = c.post("/api/notebooks", json={"module_id": module, "name": "VERTRAULICHER_NAME", "description": "VERTRAULICHE_BESCHREIBUNG"}).json()
    monkeypatch.setattr(youtube, "fetch_transcript", lambda _: transcript())
    c.post(f"/api/notebooks/{book['id']}/youtube", json={"url": URL, "title": "VERTRAULICHER_TITEL"})
    c.app.state.indexer.drain()
    c.post("/api/events", json={"name": "view_opened", "props": {"bereich": "notebooks", "url": URL}})
    conn = connect(c.app.state.db_path)
    try:
        props = "\n".join(r[0] for r in conn.execute("SELECT props FROM events"))
        assert "VERTRAULICH" not in props and IDENTIFIER not in props and "synthetische" not in props
        assert conn.execute("SELECT props FROM events WHERE name = 'youtube_imported'").fetchone()[0] == '{"erfolg": true}'
        assert '"notebooks"' in props and "youtube" not in props
    finally:
        conn.close()
