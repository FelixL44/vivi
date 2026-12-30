"""Löschen mit „Rückgängig“: Karten, Begriffe, Erinnerungen."""

from conftest import folder
from test_chat import c, llm  # noqa: F401 (Fixtures)


def module(c):
    return folder(c, "Entwicklungspsychologie")


def test_card_comes_back_with_its_level(c):
    new = lambda front: c.post("/api/cards", json={"front": front, "back": "b", "module_id": module(c)}).json()["id"]
    card = new("A")
    c.post(f"/api/cards/{card}/review", json={"known": True})
    before = c.get("/api/cards").json()
    key = c.delete(f"/api/cards/{card}").json()["undo"]
    assert c.get("/api/cards").json() == []  # sofort weg, nicht erst nach Ablauf der Frist

    other = new("B")  # SQLite vergibt die frei gewordene Nummer neu
    assert other == card
    restored = c.post(f"/api/undo/{key}").json()["id"]
    cards = {x["front"]: x for x in c.get("/api/cards").json()}
    assert cards["A"] == {**before[0], "id": restored} and cards["B"]["id"] == other
    assert c.post(f"/api/undo/{key}").status_code == 404  # nur einmal


def test_term_and_memory_come_back(c):
    term = c.post("/api/glossary", json={"term": "Bindung", "definition": "x", "module_id": module(c)}).json()["id"]
    key = c.delete(f"/api/glossary/{term}").json()["undo"]
    c.post("/api/glossary", json={"term": "Bindung", "definition": "neu", "module_id": module(c)})
    assert c.post(f"/api/undo/{key}").status_code == 409  # gibt es schon wieder

    memory = c.post("/api/memories", json={"text": "Ich studiere Psychologie."}).json()["id"]
    key = c.delete(f"/api/memories/{memory}").json()["undo"]
    assert c.post(f"/api/undo/{key}").json() == {"id": memory}
    assert len(c.get("/api/memories").json()) == 1
    key = c.delete(f"/api/memories/{memory}").json()["undo"]
    c.delete("/api/memories")  # „Alle löschen“ heißt alle
    assert c.post(f"/api/undo/{key}").status_code == 404


def test_module_gone_says_so(c):
    card = c.post("/api/cards", json={"front": "A", "back": "b", "module_id": module(c)}).json()["id"]
    key = c.delete(f"/api/cards/{card}").json()["undo"]
    c.delete(f"/api/folders/{module(c)}")
    r = c.post(f"/api/undo/{key}")
    assert (r.status_code, r.json()["detail"]) == (409, "Das Modul dazu gibt es nicht mehr.")
