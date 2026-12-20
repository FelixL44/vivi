"""„Frag mich ab“: Frage aus einem Abschnitt im gewählten Bereich, Bewertung der Antwort."""

from unittest.mock import Mock

import pytest

from conftest import folder, upload
from studirag import providers, quiz
from test_providers import completion

pytestmark = pytest.mark.usefixtures("paragraphs_as_pages")
LONG = "Objektpermanenz entwickelt sich nach Piaget im sensomotorischen Stadium. " * 5


class Replies:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, settings):
        return self

    def complete_json(self, model, messages, schema):
        self.calls.append((model, messages))
        return self.replies.pop(0)


@pytest.fixture
def c(client):
    upload(client, {"Entwicklungspsychologie/Skript/piaget.txt": f"Kurz\n\n{LONG}", "Statistik/Skript/t-test.txt": "Kurz"})
    client.put("/api/settings", json={"chat_model": "qwen2.5:3b", "cards_model": "qwen2.5:7b"})
    return client


def test_question_comes_from_a_long_section_in_the_chosen_module(c, monkeypatch):
    model = Replies(
        {"frage": "", "antwort": ""},  # kein Lernstoff
        {"frage": "客体永久性什么时候出现？", "antwort": "Im sensomotorischen Stadium."},  # ins Chinesische gerutscht
        {"frage": "Wann entsteht Objektpermanenz?", "antwort": "Im sensomotorischen Stadium."},
    )
    monkeypatch.setattr(quiz, "get_provider", model)
    r = c.post("/api/quiz/question", json={"folder_id": folder(c, "Entwicklungspsychologie")})
    assert r.status_code == 200, r.text
    assert r.json()["question"] == "Wann entsteht Objektpermanenz?"
    assert r.json()["source"]["label"] == "piaget.txt, S. 2"  # nicht der kurze Abschnitt auf S. 1
    assert len(model.calls) == 3  # beide unbrauchbaren Antworten: neuer Versuch
    assert model.calls[0][0] == "qwen2.5:7b"


def test_multiple_choice_mixes_the_options_and_marks_the_right_one(c, monkeypatch):
    good = {
        "kernaussage": "Objektpermanenz entsteht im sensomotorischen Stadium.",
        "frage": "Wann entsteht Objektpermanenz?",
        "richtig": "Im sensomotorischen Stadium",
        "falsch": ["Im präoperationalen Stadium", "Im konkret-operationalen Stadium", "Im formal-operationalen Stadium"],
    }
    twice = {**good, "falsch": ["Im präoperationalen Stadium", "im präoperationalen Stadium", "Nie"]}
    model = Replies(twice, good)  # doppelte Antwort: neuer Versuch
    monkeypatch.setattr(quiz, "get_provider", model)
    r = c.post("/api/quiz/question", json={"folder_id": folder(c, "Entwicklungspsychologie"), "choice": True})
    assert r.status_code == 200, r.text
    q = r.json()
    assert sorted(q["options"]) == sorted([good["richtig"], *good["falsch"]])
    assert q["options"][q["correct"]] == q["expected"] == "Im sensomotorischen Stadium"
    assert q["explanation"] == good["kernaussage"]
    assert len(model.calls) == 2 and "Multiple-Choice" in model.calls[0][1][0]["content"]


def test_question_needs_indexed_files(c):
    r = c.post("/api/quiz/question", json={"folder_id": c.post("/api/folders", json={"name": "Leer"}).json()["id"]})
    assert r.status_code == 400 and "keine eingelesenen Dateien" in r.json()["detail"]


def test_grading_returns_a_known_verdict(c, monkeypatch):
    monkeypatch.setattr(quiz, "get_provider", Replies({"bewertung": "richtig", "rueckmeldung": "Genau."}, {"bewertung": "??", "rueckmeldung": ""}))
    body = {"question": "Wann?", "expected": "Im sensomotorischen Stadium.", "answer": "Sensomotorisch"}
    assert c.post("/api/quiz/grade", json=body).json() == {"verdict": "richtig", "feedback": "Genau."}
    assert c.post("/api/quiz/grade", json=body).json()["verdict"] == "teilweise"
    assert c.post("/api/quiz/grade", json={**body, "answer": ""}).status_code == 422


@pytest.mark.parametrize("server", ["ollama", "openai"])
@pytest.mark.parametrize("route,body,text", [
    ("question", {}, '{"frage": "Wann?", "antwort": "Ein abgeschnittener"}'),
    ("grade", {"question": "Wann?", "expected": "Ab acht Monaten", "answer": "Mit acht Monaten"},
     '{"bewertung": "richtig", "rueckmeldung": "Ein abgeschnittener"}'),
])
def test_incomplete_quiz_output_cannot_be_a_question_or_grade(c, monkeypatch, server, route, body, text):
    c.put("/api/settings", json={"provider": server, "openai_url": "http://127.0.0.1:1234/v1"})
    monkeypatch.setattr(quiz, "get_provider", providers.get_provider)
    monkeypatch.setattr(providers.Ollama, "thinks", lambda *args: False)
    response = Mock(status_code=200, text=completion(server, text, "length"))
    monkeypatch.setattr(providers, "_ollama_post", lambda *args, **kwargs: response)
    monkeypatch.setattr(providers, "_openai_post", lambda *args, **kwargs: response)
    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: response)
    r = c.post(f"/api/quiz/{route}", json=body)
    assert r.status_code == 503 and "Ausgabelimit" in r.json()["detail"]
