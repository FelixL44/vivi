"""Erinnerungen (FEL-189): speichern, „Merk dir …“, automatisch merken, in den Prompt, nie an die falsche Stelle."""

import json

import pytest
from conftest import folder
from test_chat import FakeModel, ask, c, llm, new_chat  # noqa: F401 (Fixtures)

from studirag import memory, providers

pytestmark = pytest.mark.usefixtures("paragraphs_as_pages")


class FakeExtractor:
    """Lernmodell für die Extraktion: merkt sich die Anfragen, liefert vorgegebene Operationen."""

    def __init__(self):
        self.calls: list[list[dict]] = []
        self.ops: list[dict] = []

    def __call__(self, settings):
        return self

    def complete_json(self, model, messages, schema):
        self.calls.append(messages)
        return {"operationen": self.ops}


@pytest.fixture
def extractor(monkeypatch):
    fake = FakeExtractor()
    monkeypatch.setattr(memory, "get_provider", fake)
    return fake


def memories(c):
    return {m["text"]: m for m in c.get("/api/memories").json()}


def user_message(llm) -> str:
    return llm.calls[-1][1][-1]["content"]


def test_crud_export_and_forget_everything(c):
    m = c.post("/api/memories", json={"text": "Studiert Psychologie im 3. Semester."}).json()
    assert m["kategorie"] == "studium" and m["quelle"] == "manuell" and m["status"] == "aktiv"
    c.patch(f"/api/memories/{m['id']}", json={"text": "Studiert Psychologie im 4. Semester.", "nur_lokal": True, "angepinnt": True})
    assert memories(c)["Studiert Psychologie im 4. Semester."]["nur_lokal"] is True
    export = c.get("/api/memories/export")
    assert "attachment" in export.headers["content-disposition"] and export.json()[0]["text"].endswith("4. Semester.")
    c.post("/api/memories", json={"text": "Mag Eselsbrücken."})
    assert c.delete("/api/memories").json() == {"deleted": 2} and memories(c) == {}
    assert c.patch(f"/api/memories/{m['id']}", json={"text": "x"}).status_code == 404


def test_merk_dir_saves_immediately_without_model(c, llm):
    chat = new_chat(c)
    events = ask(c, chat["id"], "Merk dir, dass ich Fachbegriffe auch auf Englisch lernen will.")
    assert llm.calls == []  # kein Modell gefragt
    saved = next(e for e in events if e["type"] == "memory_saved")
    assert saved["text"] == "Dass ich Fachbegriffe auch auf Englisch lernen will."
    assert "merke ich mir" in "".join(e.get("text", "") for e in events if e["type"] == "token")
    m = memories(c)[saved["text"]]
    assert m["kategorie"] == "lernstil" and m["chat_id"] == chat["id"]
    messages = c.get(f"/api/chats/{chat['id']}").json()["messages"]
    assert [x["role"] for x in messages] == ["user", "assistant"]


def test_memories_go_into_her_message_not_the_system_prompt(c, llm):
    c.post("/api/memories", json={"text": "Möchte am Ende eine kurze Eselsbrücke."})
    chat = new_chat(c)
    events = ask(c, chat["id"], "Wann entwickelt sich Objektpermanenz?")
    system, user = llm.calls[-1][1][0]["content"], user_message(llm)
    assert "Eselsbrücke" not in system and user.startswith(memory.BLOCK_HEAD) and "Möchte am Ende eine kurze Eselsbrücke." in user
    used = next(e for e in events if e["type"] == "memories")["items"]
    assert [m["text"] for m in used] == ["Möchte am Ende eine kurze Eselsbrücke."]
    answer = c.get(f"/api/chats/{chat['id']}").json()["messages"][-1]
    assert answer["memories"] == used  # „Benutzte Erinnerungen“ auch später noch
    c.put("/api/settings", json={"memory": False})
    ask(c, chat["id"], "Und wann genau?")
    assert memory.BLOCK_HEAD not in user_message(llm)


def test_module_memories_only_in_their_module(c, llm):
    entw = folder(c, "Entwicklungspsychologie")
    sozial = folder(c, "Sozialpsychologie")
    c.post("/api/memories", json={"text": "Schreibt die Klausur in Entwicklungspsychologie am 3. Februar.", "module_id": entw})
    ask(c, new_chat(c, sozial)["id"], "Wie viele gingen bis 450 Volt?")
    assert memory.BLOCK_HEAD not in user_message(llm)
    ask(c, new_chat(c, entw)["id"], "Wann entwickelt sich Objektpermanenz?")
    assert "3. Februar" in user_message(llm)


def test_cloud_models_get_no_local_only_memories(c, llm, monkeypatch):
    c.post("/api/memories", json={"text": "Hat eine Lese-Rechtschreib-Schwäche."})
    local_only = c.post("/api/memories", json={"text": "Wohnt in Graz."}).json()
    c.patch(f"/api/memories/{local_only['id']}", json={"nur_lokal": True})
    monkeypatch.setitem(providers.CLOUD_PROVIDERS, "anthropic", llm)
    llm.list_models = lambda: ["claude/sonnet"]
    entw = folder(c, "Entwicklungspsychologie")
    c.patch(f"/api/folders/{entw}", json={"freigabe": ["anthropic"]})
    chat = new_chat(c, entw)
    r = c.post(f"/api/chats/{chat['id']}/messages", json={"content": "Wann entwickelt sich Objektpermanenz?", "model": "claude/sonnet"})
    assert r.status_code == 200, r.text
    sent = user_message(llm)
    assert "Lese-Rechtschreib-Schwäche" in sent and "Graz" not in sent
    c.put("/api/settings", json={"memory_cloud": False})
    c.post(f"/api/chats/{chat['id']}/messages", json={"content": "Und wann genau?", "model": "claude/sonnet"})
    assert memory.BLOCK_HEAD not in user_message(llm)


def test_extraction_sees_only_her_messages_and_applies_operations(c, llm, extractor):
    old = c.post("/api/memories", json={"text": "Schreibt die Statistik-Klausur am 3. Februar."}).json()
    chat = new_chat(c)
    ask(c, chat["id"], "Wann entwickelt sich Objektpermanenz?")  # ohne Bezug auf sie: wird gar nicht geprüft
    ask(c, chat["id"], "Meine Statistik-Klausur wurde auf den 10. Februar verschoben, und ich lerne am liebsten mit Eselsbrücken.")
    extractor.ops = [
        {"op": "UPDATE", "id": old["id"], "text": "Schreibt die Statistik-Klausur am 10. Februar.", "kategorie": "termin"},
        {"op": "ADD", "text": "Lernt am liebsten mit Eselsbrücken.", "kategorie": "lernstil"},
        {"op": "ADD", "text": "Lernt am liebsten mit Eselsbrücken."},  # doppelt
        {"op": "DELETE", "id": 999},  # gibt es nicht
        {"op": "ADD", "text": "学习"},  # fremde Schrift
    ]
    new = memory.run_extraction(c.app, chat["id"])
    prompt = extractor.calls[-1][1]["content"]
    assert "verschoben" in prompt and "Objektpermanenz" not in prompt  # nur ihre Nachricht mit Bezug auf sie
    assert "acht Monaten" not in prompt and "Quellen" not in prompt  # keine Antworten, keine Quellen
    assert f"[{old['id']}] Schreibt die Statistik-Klausur am 3. Februar." in prompt
    assert len(new) == 2
    now = memories(c)
    assert set(now) == {"Schreibt die Statistik-Klausur am 10. Februar.", "Lernt am liebsten mit Eselsbrücken."}
    assert all(m["quelle"] == "chat" and not m["gesehen"] for m in now.values())
    assert {m["text"] for m in c.get("/api/memories/neu").json()} == set(now)  # Hinweis im Chat
    extractor.calls.clear()
    assert memory.run_extraction(c.app, chat["id"]) == [] and extractor.calls == []  # schon geprüft

    # Rückgängig: die neue Fassung verschwindet, die alte gilt wieder
    updated = now["Schreibt die Statistik-Klausur am 10. Februar."]
    c.post(f"/api/memories/{updated['id']}/undo")
    assert "Schreibt die Statistik-Klausur am 3. Februar." in memories(c)


def test_delete_operation_archives_and_can_be_undone(c, llm, extractor):
    fact = c.post("/api/memories", json={"text": "Möchte Eselsbrücken."}).json()
    chat = new_chat(c)
    ask(c, chat["id"], "Ich brauche ab jetzt keine Eselsbrücken mehr.")
    extractor.ops = [{"op": "DELETE", "id": fact["id"]}]
    memory.run_extraction(c.app, chat["id"])
    assert memories(c) == {} and c.get("/api/memories/neu").json()[0]["status"] == "archiviert"
    c.post(f"/api/memories/{fact['id']}/undo")
    assert "Möchte Eselsbrücken." in memories(c)


def test_with_confirmation_new_facts_wait_for_her_ok(c, llm, extractor):
    c.put("/api/settings", json={"memory_auto": "fragen"})
    old = c.post("/api/memories", json={"text": "Schreibt Statistik am 3. Februar."}).json()
    chat = new_chat(c)
    ask(c, chat["id"], "Meine Statistikklausur ist jetzt am 10. Februar.")
    extractor.ops = [{"op": "UPDATE", "id": old["id"], "text": "Schreibt Statistik am 10. Februar."}]
    (proposal,) = memory.run_extraction(c.app, chat["id"])
    assert memories(c)["Schreibt Statistik am 10. Februar."]["status"] == "vorschlag"
    ask(c, chat["id"], "Wann entwickelt sich Objektpermanenz?")
    about = user_message(llm).split("Quellen:")[0]
    assert "3. Februar" in about and "10. Februar" not in about  # Vorschläge gehen nicht mit
    c.patch(f"/api/memories/{proposal}", json={"status": "aktiv"})
    assert set(memories(c)) == {"Schreibt Statistik am 10. Februar."}


def test_automatic_off_never_asks_the_model(c, llm, extractor):
    c.put("/api/settings", json={"memory_auto": "aus"})
    chat = new_chat(c)
    ask(c, chat["id"], "Ich studiere Psychologie im 3. Semester.")
    assert memory.run_extraction(c.app, chat["id"]) == [] and extractor.calls == []


def test_many_memories_only_the_most_similar_go_along():
    facts = [{"id": i, "text": f"Fakt {i}", "angepinnt": int(i == 0), "kategorie": "lernstil" if i == 30 else "profil",
              "vektor": None, "vektor_modell": None} for i in range(40)]
    import numpy as np

    vecs = np.eye(40, dtype=np.float32)
    chosen = memory.pick(facts, lambda: vecs[7], lambda rows: np.stack([vecs[f["id"]] for f in rows]))
    # angepinnt und Lernstil immer, dann die ähnlichsten
    assert [f["id"] for f in chosen[:3]] == [0, 30, 7] and len(chosen) == 2 + memory.TOP_K
    assert len(memory.pick(facts[:5], lambda: None, lambda rows: None, fast=True)) == memory.FAST_K


def test_validate_drops_invalid_operations():
    facts = [{"id": 3, "text": "Studiert Jura."}]
    ops = memory.validate([{"op": "UPDATE", "id": 4, "text": "x"}, {"op": "ADD", "text": "studiert jura"}, {"op": "ADD", "text": ""},
                           {"op": "NOOP"}, "kaputt", {"op": "ADD", "text": "Hat am 3.2. Prüfung."}], facts)
    assert ops == [{"op": "ADD", "text": "Hat am 3.2. Prüfung.", "kategorie": "termin"}]
    assert memory.validate(json.loads('"keine Liste"'), facts) == []


def test_prefilter_skips_plain_questions_but_not_moved_exams():
    assert not memory.needs_check("Was ist Konformität?")
    assert memory.needs_check("Ich studiere Jura.") and memory.needs_check("Die Klausur wurde auf den 21.3. verschoben.")


def test_merk_dir_is_not_replayed_as_previous_question_to_cloud_or_exa(c, llm, monkeypatch):
    from studirag import exa

    monkeypatch.setitem(providers.CLOUD_PROVIDERS, "anthropic", llm)
    llm.list_models = lambda: ["claude/haiku"]
    entw = folder(c, "Entwicklungspsychologie")
    c.patch(f"/api/folders/{entw}", json={"freigabe": ["anthropic"]})

    # 1. memory_cloud aus: „Merk dir …“ darf nicht als „Vorige Frage“ an die Cloud-CLI gehen
    c.put("/api/settings", json={"memory_cloud": False, "web_search": False})
    chat1 = new_chat(c, entw)
    ask(c, chat1["id"], "Merk dir: MARKER-CLOUD-AUS")
    c.post(f"/api/chats/{chat1['id']}/messages", json={"content": "Wann entwickelt sich Objektpermanenz?", "model": "claude/haiku"})
    assert "MARKER-CLOUD-AUS" not in user_message(llm)

    # 2. memory_cloud an, aber Erinnerung auf „nur lokal“ gesetzt
    c.put("/api/settings", json={"memory_cloud": True})
    chat2 = new_chat(c, entw)
    events = ask(c, chat2["id"], "Merk dir: MARKER-NUR-LOKAL")
    mem_id = next(e["id"] for e in events if e["type"] == "memory_saved")
    c.patch(f"/api/memories/{mem_id}", json={"nur_lokal": True})
    c.post(f"/api/chats/{chat2['id']}/messages", json={"content": "Wann entwickelt sich Objektpermanenz?", "model": "claude/haiku"})
    assert "MARKER-NUR-LOKAL" not in user_message(llm)

    # Normale Rückfrage im selben Chat funktioniert weiter
    c.post(f"/api/chats/{chat2['id']}/messages", json={"content": "Und in welcher Phase?", "model": "claude/haiku"})
    assert "Vorige Frage: Wann entwickelt sich Objektpermanenz?" in user_message(llm)

    # 3. Internetsuche: „Merk dir …“ darf nicht in die Exa-Anfrage gelangen
    exa_queries = []
    monkeypatch.setattr(exa, "search", lambda key, query, count: exa_queries.append(query) or [])
    c.put("/api/settings", json={"exa_api_key": "exa_dummy", "web_search": True})
    chat3 = new_chat(c, entw)
    ask(c, chat3["id"], "Merk dir: MARKER-EXA-PRIVAT")
    ask(c, chat3["id"], "Was ist Objektpermanenz?")
    assert exa_queries == ["Was ist Objektpermanenz?"]


def test_apply_update_sets_nur_lokal_in_the_initial_insert(c):
    from studirag.db import connect

    old = c.post("/api/memories", json={"text": "Wohnt in Graz."}).json()
    c.patch(f"/api/memories/{old['id']}", json={"nur_lokal": True, "angepinnt": True})
    conn = connect(c.app.state.db_path)
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    try:
        (new_id,) = memory.apply(conn, [{"op": "UPDATE", "id": old["id"], "text": "Wohnt in Wien.", "kategorie": "profil"}], None, confirm=False)
        row = conn.execute("SELECT nur_lokal, angepinnt FROM memories WHERE id = ?", (new_id,)).fetchone()
        assert (row["nur_lokal"], row["angepinnt"]) == (1, 1)
    finally:
        conn.set_trace_callback(None)
        conn.close()
    assert not any("UPDATE memories SET nur_lokal" in s for s in statements)


