"""„Fehler oder Idee melden“: erst gespeichert, dann gesendet; ohne Netz beim nächsten Start noch einmal."""

import json

import httpx

from studirag import feedback
from studirag.db import connect

CLIENT = httpx.Client


def fake(monkeypatch, status):
    seen = []

    def handle(request):
        seen.append(request)
        if status is None:
            raise httpx.ConnectError("kein Netz")
        return httpx.Response(status)

    monkeypatch.setattr(feedback.httpx, "Client", lambda **kw: CLIENT(transport=httpx.MockTransport(handle), **kw))
    return seen


def test_only_the_listed_facts_leave_the_laptop(client, monkeypatch):
    client.post("/api/folders", json={"name": "Geheimes Modul"})
    client.put("/api/settings", json={"user_name": "Lena"})
    seen = fake(monkeypatch, 204)

    assert client.post("/api/feedback/report", json={"kind": "fehler", "text": " Chat hängt ", "page": "Chat"}).json() == {"sent": True}
    assert client.post("/api/feedback/report", json={"kind": "idee", "text": "Mehr Töne", "page": "Karteikarten"}).json() == {"sent": True}

    bug, idea = (json.loads(r.content) for r in seen)
    assert {str(r.url) for r in seen} == {"https://felixlick.me/vivi/feedback"}
    assert set(bug) == {"id", "kind", "body", "page", "name", "version", "device"} and set(idea) == set(bug) - {"device"}
    assert (bug["kind"], bug["body"], bug["page"], bug["name"]) == ("fehler", "Chat hängt", "Chat", "Lena")
    # ein Modulname kommt auch als „Bereich“ nicht durch; leere und zu lange Texte ebenso wenig
    for wrong in ({"page": "Geheimes Modul"}, {"text": "  "}, {"text": "x" * 2001}, {"kind": "lob"}):
        assert client.post("/api/feedback/report", json={"kind": "idee", "text": "x", "page": "Chat"} | wrong).status_code == 422
    assert len(seen) == 2


def test_a_report_that_did_not_arrive_goes_out_at_the_next_start(client, monkeypatch):
    seen = fake(monkeypatch, None)
    assert client.post("/api/feedback/report", json={"kind": "idee", "text": "A", "page": "Chat"}).json() == {"sent": False}
    fake(monkeypatch, 503)
    assert client.post("/api/feedback/report", json={"kind": "idee", "text": "B", "page": "Chat"}).json() == {"sent": False}

    again = fake(monkeypatch, 204)
    feedback.send_waiting(client.app)
    assert {json.loads(r.content)["body"] for r in again} == {"A", "B"}
    assert json.loads(seen[0].content)["id"] in {json.loads(r.content)["id"] for r in again}  # dieselbe Nummer, also nie ein doppeltes Ticket
    conn = connect(client.app.state.db_path)
    assert conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 0
    conn.close()
