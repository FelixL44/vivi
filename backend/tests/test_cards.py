"""Karteikarten: von Hand, aus dem Chat, vom Modell vorgeschlagen; Lernen mit gut / weniger gut / verwerfen."""

import json
import time
from unittest.mock import Mock

import pytest

from conftest import folder, upload
from studirag import cards, jobs, providers
from studirag.providers import ProviderError
from test_providers import completion

pytestmark = pytest.mark.usefixtures("paragraphs_as_pages")


@pytest.fixture
def c(client):
    upload(client, {"Entwicklungspsychologie/Skript/piaget.txt": "Einleitung\n\nObjektpermanenz ab acht Monaten\n\nKritik von Baillargeon"})
    return client


def new_card(c, front="Was ist Objektpermanenz?", back="Wissen, dass Dinge weiter existieren.", **extra):
    r = c.post("/api/cards", json={"front": front, "back": back, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def cards_of(c, **params):
    return c.get("/api/cards", params=params).json()


def file_id(c, name="piaget.txt"):
    return next(f["id"] for f in c.get("/api/tree").json()["files"] if f["name"] == name)


def test_own_card_belongs_to_the_module_even_if_a_folder_is_given(c):
    module = folder(c, "Entwicklungspsychologie")
    card = new_card(c, module_id=folder(c, "Skript"))
    assert (card["module_id"], card["level"], card["status"], card["source"]) == (module, 0, "active", None)
    assert c.post("/api/cards", json={"front": "x", "back": "y"}).status_code == 400  # ohne Modul und Quelle


def test_card_from_chat_takes_module_and_source_from_the_file(c):
    card = new_card(c, file_id=file_id(c), page=2)
    assert card["module_id"] == folder(c, "Entwicklungspsychologie")
    assert card["source"] == {"file_id": file_id(c), "file": "piaget.txt", "page": 2, "label": "piaget.txt, S. 2"}


def test_weak_cards_come_first(c):
    module = folder(c, "Entwicklungspsychologie")
    a, b, d = (new_card(c, front=f, module_id=module)["id"] for f in ("A", "B", "C"))
    c.post(f"/api/cards/{a}/review", json={"known": True})
    c.post(f"/api/cards/{b}/review", json={"known": True})
    c.post(f"/api/cards/{b}/review", json={"known": True})
    assert [x["front"] for x in cards_of(c, module_id=module)] == ["C", "A", "B"]  # Stufen 0, 1, 2

    c.post(f"/api/cards/{b}/review", json={"known": False})  # weniger gut: zurück auf Stufe 0
    order = cards_of(c, module_id=module)
    assert [x["front"] for x in order] == ["C", "B", "A"]  # C nie gesehen, B gerade gesehen
    assert order[1]["level"] == 0


def test_level_has_an_upper_limit(c):
    card_id = new_card(c, module_id=folder(c, "Entwicklungspsychologie"))["id"]
    for _ in range(cards.MAX_LEVEL + 3):
        level = c.post(f"/api/cards/{card_id}/review", json={"known": True}).json()["level"]
    assert level == cards.MAX_LEVEL


def test_edit_discard_and_cascades(c):
    card = new_card(c, file_id=file_id(c), page=1)
    assert c.patch(f"/api/cards/{card['id']}", json={"back": "neu"}).json()["back"] == "neu"
    c.delete(f"/api/files/{file_id(c)}")
    assert c.get("/api/cards").json()[0]["source"] is None  # Datei weg, Karte bleibt
    assert c.delete(f"/api/cards/{card['id']}").status_code == 200  # „verwerfen“
    assert cards_of(c) == []

    other = new_card(c, module_id=folder(c, "Entwicklungspsychologie"))
    c.delete(f"/api/folders/{folder(c, 'Entwicklungspsychologie')}")
    assert c.post(f"/api/cards/{other['id']}/review", json={"known": True}).status_code == 404  # mit dem Modul gelöscht


class FakeModel:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, []

    def __call__(self, settings):
        return self

    def complete_json(self, model, messages, schema):
        self.calls.append(messages)
        self.model = model
        if self.error:
            raise self.error
        return self.reply


def wait_for(c, job_id):
    for _ in range(100):
        job = next(j for j in c.get("/api/jobs").json() if j["id"] == job_id)
        if job["status"] in ("done", "error", "interrupted"):
            return job
        time.sleep(0.05)
    raise AssertionError("Kartenerzeugung hängt")


def test_generated_cards_arrive_as_drafts_with_their_page(c, monkeypatch):
    reply = {
        "karten": [
            {"frage": "Ab wann gibt es Objektpermanenz?", "antwort": "Ab etwa acht Monaten.", "abschnitt": 2},
            {"frage": "Wer kritisierte Piaget?", "antwort": "Baillargeon.", "abschnitt": 3},
            {"frage": "", "antwort": "leer, wird übersprungen", "abschnitt": 1},
            {"frage": "Falsche Nummer", "antwort": "landet beim ersten Abschnitt", "abschnitt": 99},
            {"frage": "wer kritisierte Piaget?", "antwort": "doppelt, wird übersprungen", "abschnitt": 3},
            {"frage": "客体永久性是什么？", "antwort": "ins Chinesische gerutscht, wird übersprungen", "abschnitt": 2},
        ]
    }
    model = FakeModel(reply)
    monkeypatch.setattr(jobs, "get_provider", model)
    c.put("/api/settings", json={"chat_model": "qwen2.5:3b", "cards_model": "qwen2.5:7b"})
    job = c.post("/api/cards/generate", json={"file_id": file_id(c), "count": 6}).json()
    done = wait_for(c, job["id"])
    assert done["created"] == 3 and done["received"] == 6  # erhalten vs. übrig nach dem Aussortieren

    drafts = cards_of(c, status="draft")
    assert [(d["front"], d["page"]) for d in drafts] == [
        ("Ab wann gibt es Objektpermanenz?", 2),
        ("Wer kritisierte Piaget?", 3),
        ("Falsche Nummer", 1),
    ]
    assert "genau 6 Karteikarten" in model.calls[0][0]["content"]
    assert model.model == "qwen2.5:7b"  # eigenes Modell für Karteikarten, nicht das schnelle Chat-Modell
    assert "[2] piaget.txt, S. 2\nObjektpermanenz" in model.calls[0][1]["content"]
    assert cards_of(c) == []  # Entwürfe zählen noch nicht zum Lernen

    accepted = c.patch(f"/api/cards/{drafts[0]['id']}", json={"accept": True}).json()
    assert accepted["status"] == "active" and len(cards_of(c)) == 1


def test_generation_errors_are_shown_in_the_job(c, monkeypatch):
    monkeypatch.setattr(jobs, "get_provider", FakeModel(error=ProviderError("Ollama ist nicht erreichbar.")))
    job = c.post("/api/cards/generate", json={"file_id": file_id(c)}).json()
    assert wait_for(c, job["id"])["error"] == "Ollama ist nicht erreichbar."


@pytest.mark.parametrize("server", ["ollama", "openai"])
@pytest.mark.parametrize("kind,key,items", [
    ("cards", "karten", [{"frage": "Wann?", "antwort": "Ein abgeschnittener", "abschnitt": 1}]),
    ("glossary", "begriffe", [{"begriff": "Power", "definition": "Ein abgeschnittener", "abschnitt": 1}]),
])
def test_limited_learning_output_is_reported_and_never_saved(c, monkeypatch, server, kind, key, items):
    c.put("/api/settings", json={"provider": server, "openai_url": "http://127.0.0.1:1234/v1"})
    monkeypatch.setattr(jobs, "get_provider", providers.get_provider)
    monkeypatch.setattr(providers.Ollama, "thinks", lambda *args: False)
    response = Mock(status_code=200, text=completion(server, json.dumps({key: items}), "length"))
    monkeypatch.setattr(providers, "_ollama_post", lambda *args, **kwargs: response)
    monkeypatch.setattr(providers, "_openai_post", lambda *args, **kwargs: response)
    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: response)
    job = c.post(f"/api/{kind}/generate", json={"file_id": file_id(c)}).json()
    finished = wait_for(c, job["id"])
    assert finished["status"] == "error" and "Ausgabelimit" in finished["error"]
    assert c.get("/api/cards?status=draft").json() == []
    assert c.get("/api/glossary").json() == []


def test_generation_needs_an_indexed_file(c):
    mid = folder(c, "Entwicklungspsychologie")
    c.post("/api/files", data={"folder_id": mid, "paths": ["daten.sav"]}, files=[("files", ("x", b"x"))])
    r = c.post("/api/cards/generate", json={"file_id": file_id(c, "daten.sav")})
    assert r.status_code == 409 and "eingelesen" in r.json()["detail"]


def test_sections_are_spread_over_the_whole_file():
    assert jobs.pick_evenly(list(range(10)), 3) == [0, 4, 9]  # 4,5 rundet auf 4
    assert jobs.pick_evenly(list(range(10)), 1) == [5]
    assert jobs.pick_evenly([0, 1], 5) == [0, 1]
