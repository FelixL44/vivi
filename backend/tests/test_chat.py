"""Chat: Ablauf, Prompt, Quellen, Verlauf, Fehler. Das Sprachmodell ist eine Attrappe."""

import json
from unittest.mock import Mock

import httpx
import pytest

from conftest import folder, upload
from studirag import chat, providers, search
from studirag.db import connect
from studirag.providers import ProviderError
from test_providers import lines

pytestmark = pytest.mark.usefixtures("paragraphs_as_pages")


class FakeModel:
    """Ersetzt get_provider(): merkt sich jede Anfrage und streamt eine feste Antwort."""

    def __init__(self):
        self.calls: list[tuple[str, list[dict]]] = []
        self.reply = ["Objektpermanenz entsteht ", "mit etwa acht Monaten [1]."]
        self.first_replies: list[list[str]] = []  # Antworten für die ersten Aufrufe, danach self.reply
        self.fail_before: Exception | None = None
        self.fail_midway = False

    def __call__(self, settings):
        return self

    def chat_stream(self, model, messages):
        if self.fail_before:
            raise self.fail_before
        self.calls.append((model, messages))
        reply = self.first_replies.pop(0) if self.first_replies else self.reply

        def tokens():
            for i, text in enumerate(reply):
                if self.fail_midway and i == 1:
                    raise ProviderError("Ollama meldet einen Fehler: zu wenig Arbeitsspeicher")
                yield text

        return tokens()


@pytest.fixture
def llm(monkeypatch):
    fake = FakeModel()
    monkeypatch.setattr(chat, "get_provider", fake)
    return fake


@pytest.fixture
def c(client, llm):
    upload(
        client,
        {
            "Entwicklungspsychologie/Skript/piaget.txt": "Einleitung\n\nObjektpermanenz entwickelt sich ab etwa acht Monaten",
            "Entwicklungspsychologie/Folien/bindung.pptx": "Titel\n\nFremde Situation mit acht Episoden",
            "Sozialpsychologie/Notizen/milgram.txt": "Milgram: 65 Prozent gingen bis 450 Volt",
        },
    )
    client.put("/api/settings", json={"chat_model": "qwen2.5:7b"})
    return client


def new_chat(c, folder_id=None, file_ids=None):
    r = c.post("/api/chats", json={"folder_id": folder_id, "file_ids": file_ids})
    assert r.status_code == 200, r.text
    return r.json()


def ask(c, chat_id, question):
    r = c.post(f"/api/chats/{chat_id}/messages", json={"content": question})
    assert r.status_code == 200, r.text
    return [json.loads(line) for line in r.text.splitlines()]


def test_answer_streams_sources_then_tokens_and_is_saved(c):
    chat_id = new_chat(c)["id"]
    events = ask(c, chat_id, "Ab wann gibt es Objektpermanenz?")

    assert [e["type"] for e in events] == ["sources", "token", "token", "done"]
    first = events[0]["sources"][0]
    assert (first["n"], first["label"], first["module"], first["folder"]) == (1, "piaget.txt, S. 2", "Entwicklungspsychologie", "Skript")
    assert "".join(e["text"] for e in events if e["type"] == "token") == "Objektpermanenz entsteht mit etwa acht Monaten [1]."

    saved = c.get(f"/api/chats/{chat_id}").json()
    assert saved["title"] == "Ab wann gibt es Objektpermanenz?"
    assert [(m["role"], m["content"]) for m in saved["messages"]] == [
        ("user", "Ab wann gibt es Objektpermanenz?"),
        ("assistant", "Objektpermanenz entsteht mit etwa acht Monaten [1]."),
    ]
    assert saved["messages"][1]["sources"][0]["label"] == "piaget.txt, S. 2"
    assert events[-1]["message_id"] == saved["messages"][1]["id"]


def test_prompt_has_rules_numbered_sources_and_question(c, llm):
    ask(c, new_chat(c)["id"], "Ab wann gibt es Objektpermanenz?")
    model, messages = llm.calls[0]
    assert model == "qwen2.5:7b"
    assert messages[0]["role"] == "system"
    for rule in ("auf Deutsch", "[2]", "Dazu habe ich in deinen Unterlagen nichts gefunden.", "Rate nicht", "Rückfragen",
                 "(Interpretation: …)", "Kernaussage"):
        assert rule in messages[0]["content"]
    assert "[1] piaget.txt, S. 2\n" in messages[-1]["content"]
    assert messages[-1]["content"].endswith("Frage: Ab wann gibt es Objektpermanenz?\n\nAntworte auf Deutsch.")


def test_fast_mode_uses_fewer_sources_and_short_answers(c, llm):
    upload(c, {f"Entwicklungspsychologie/Mehr/{n}.txt": f"Objektpermanenz Beispiel {n}" for n in range(6)})
    ask(c, new_chat(c)["id"], "Objektpermanenz?")
    c.put("/api/settings", json={"fast_mode": True})
    events = ask(c, new_chat(c)["id"], "Objektpermanenz?")
    assert len(events[0]["sources"]) == 3
    assert "[4]" not in llm.calls[1][1][-1]["content"]
    assert "Fasse dich kurz" in llm.calls[1][1][0]["content"]
    assert "Fasse dich kurz" not in llm.calls[0][1][0]["content"] and "[5]" in llm.calls[0][1][-1]["content"]


def test_short_answers_keep_all_sources(c, llm):
    upload(c, {f"Entwicklungspsychologie/Mehr/{n}.txt": f"Objektpermanenz Beispiel {n}" for n in range(6)})
    assert c.put("/api/settings", json={"short_answers": True}).json()["short_answers"] is True
    events = ask(c, new_chat(c)["id"], "Objektpermanenz?")
    assert len(events[0]["sources"]) == 5
    assert "Fasse dich kurz" in llm.calls[0][1][0]["content"]


def test_own_answer_style_adds_to_the_fixed_rules(c, llm):
    wish = "Lass die Quellenangaben weg."
    assert c.put("/api/settings", json={"answer_style": f" {wish} "}).json()["answer_style"] == wish
    ask(c, new_chat(c)["id"], "Objektpermanenz?")
    system, user = (m["content"] for m in llm.calls[0][1])
    assert system == chat.SYSTEM and wish in user  # feste Regeln bleiben vollständig
    assert c.put("/api/settings", json={"answer_style": "x" * 301}).status_code == 422
    c.put("/api/settings", json={"answer_style": ""})
    ask(c, new_chat(c)["id"], "Objektpermanenz?")
    assert chat.STYLE_HEAD not in llm.calls[1][1][1]["content"]


def test_follow_up_question_sees_the_previous_question_but_not_the_answer(c, llm):
    """Frühere Antworten im Prompt schrieb qwen2.5:7b bei neuen Fragen einfach ab (Pilot 25.10.2026)."""
    chat_id = new_chat(c)["id"]
    ask(c, chat_id, "Ab wann gibt es Objektpermanenz?")
    ask(c, chat_id, "Und wer hat das kritisiert?")
    _, messages = llm.calls[1]
    assert [m["role"] for m in messages] == ["system", "user"]
    assert "mit etwa acht Monaten" not in messages[-1]["content"]  # die vorige Antwort der Attrappe
    assert "Vorige Frage: Ab wann gibt es Objektpermanenz?\nFrage: Und wer hat das kritisiert?" in messages[-1]["content"]


def test_labels_name_the_unit_of_each_format():
    assert search.label("Skript.pdf", 4, "") == "Skript.pdf, S. 4"
    assert search.label("VL.pptx", 7, "") == "VL.pptx, Folie 7"
    assert search.label("Daten.xlsx", 2, "") == "Daten.xlsx, Blatt 2"
    assert search.label("Lernzettel.docx", None, "Effektstärken › Teststärke (Power)") == "Lernzettel.docx, Abschnitt „Teststärke (Power)“"
    assert search.label("notiz.txt", None, "") == "notiz.txt"


def test_scope_limits_sources_and_chat_belongs_to_module(c):
    skript = folder(c, "Skript")
    created = new_chat(c, skript)
    assert (created["module_id"], created["folder_id"]) == (folder(c, "Entwicklungspsychologie"), skript)
    sources = ask(c, created["id"], "Milgram Volt Episoden")[0]["sources"]
    assert {s["file"] for s in sources} == {"piaget.txt"}

    module_chat = new_chat(c, folder(c, "Sozialpsychologie"))
    assert module_chat["folder_id"] is None  # ganzes Modul
    assert {s["module"] for s in ask(c, module_chat["id"], "Piaget Objektpermanenz")[0]["sources"]} == {"Sozialpsychologie"}


def test_module_can_have_its_own_chat_model(c, llm):
    module = folder(c, "Sozialpsychologie")
    assert c.patch(f"/api/folders/{module}", json={"chat_model": "llama3.2:3b"}).status_code == 200
    ask(c, new_chat(c, module)["id"], "Milgram?")
    ask(c, new_chat(c)["id"], "Milgram?")  # modulübergreifend: Standardmodell
    assert [model for model, _ in llm.calls] == ["llama3.2:3b", "qwen2.5:7b"]
    assert c.patch(f"/api/folders/{folder(c, 'Notizen')}", json={"chat_model": "x"}).status_code == 400


def test_no_searchable_files_in_scope_answers_without_the_model(c, llm):
    empty = c.post("/api/folders", json={"name": "Leer", "parent_id": folder(c, "Sozialpsychologie")}).json()["id"]
    events = ask(c, new_chat(c, empty)["id"], "Was ist Konformität?")
    assert events[0]["sources"] == []
    assert events[1]["text"].startswith("Dazu habe ich in deinen Unterlagen nichts gefunden.")
    assert llm.calls == []


def test_without_chat_model_setting_explains_what_to_do(client, llm):
    client.put("/api/settings", json={"chat_model": ""})  # Standardmodell abgewählt
    chat_id = new_chat(client)["id"]
    r = client.post(f"/api/chats/{chat_id}/messages", json={"content": "Hallo?"})
    assert r.status_code == 400 and "Chat-Modell" in r.json()["detail"]


def test_model_unreachable_still_shows_sources_and_saves_nothing(c, llm):
    """Die Stellen kommen vor dem Modell (sie kann lesen, während es rechnet); scheitert es, bleibt der Chat leer."""
    llm.fail_before = ProviderError("Ollama ist nicht erreichbar. Bitte die Ollama-App starten.")
    chat_id = new_chat(c)["id"]
    events = ask(c, chat_id, "Objektpermanenz?")
    assert [e["type"] for e in events] == ["sources", "error"]
    assert events[0]["sources"] and "Ollama" in events[1]["detail"]
    saved = c.get(f"/api/chats/{chat_id}").json()
    assert (saved["messages"], saved["title"]) == ([], "Neuer Chat")


def test_answer_slipping_into_chinese_starts_over_once(c, llm):
    """qwen2.5 schrieb im Test mitten in der deutschen Antwort Chinesisch: verwerfen und einmal neu anfangen."""
    llm.first_replies = [["Power ist die Wahrscheinlichkeit, einen", "真的很好，但是"]]
    chat_id = new_chat(c)["id"]
    events = ask(c, chat_id, "Was ist Power?")
    assert [e["type"] for e in events] == ["sources", "token", "restart", "token", "token", "done"]
    assert len(llm.calls) == 2
    saved = c.get(f"/api/chats/{chat_id}").json()["messages"]
    assert [(m["role"], m["content"]) for m in saved] == [
        ("user", "Was ist Power?"),  # nur einmal, obwohl schon ein Wort der ersten Antwort kam
        ("assistant", "Objektpermanenz entsteht mit etwa acht Monaten [1]."),
    ]


def test_error_during_answer_keeps_the_partial_answer(c, llm):
    llm.fail_midway = True
    chat_id = new_chat(c)["id"]
    events = ask(c, chat_id, "Objektpermanenz?")
    assert [e["type"] for e in events] == ["sources", "token", "error"]
    assert "Arbeitsspeicher" in events[-1]["detail"]
    answer = c.get(f"/api/chats/{chat_id}").json()["messages"][1]
    assert answer["content"] == "Objektpermanenz entsteht " and answer["aborted"] == events[-1]["detail"]


@pytest.mark.usefixtures("telemetry_on")
def test_stopped_answer_is_saved_as_aborted_a_finished_one_is_not(c, llm):
    chat_id = new_chat(c)["id"]

    def stop_after_first_word():
        yield "Objektpermanenz entsteht "
        assert c.post(f"/api/chats/{chat_id}/stop").json() == {"ok": True}
        yield "mit etwa acht Monaten [1]."

    llm.first_replies = [stop_after_first_word()]
    events = ask(c, chat_id, "Objektpermanenz?")
    assert [e["type"] for e in events] == ["sources", "token", "stopped"]
    assert c.post(f"/api/chats/{chat_id}/stop").json() == {"ok": False}  # läuft nichts mehr

    assert ask(c, chat_id, "Objektpermanenz?")[-1]["type"] == "done"  # „Noch einmal fragen“
    assert "Vorige Frage" not in llm.calls[-1][1][-1]["content"]
    saved = c.get(f"/api/chats/{chat_id}").json()["messages"]
    assert [(m["content"], m["aborted"]) for m in saved if m["role"] == "assistant"] == [
        ("Objektpermanenz entsteht ", ""), ("Objektpermanenz entsteht mit etwa acht Monaten [1].", None)]
    assert saved[1]["id"] == events[-1]["message_id"]
    counted = [e["props"] for e in c.get("/api/events").json() if e["name"] == "chat_answer"]
    assert [(e["abgebrochen"], e["fehler"]) for e in counted] == [(False, False), (True, False)]


def test_stop_before_the_first_word_leaves_the_chat_unchanged(c, llm):
    chat_id = new_chat(c)["id"]

    def stop_first():
        c.post(f"/api/chats/{chat_id}/stop")
        raise ProviderError("Verbindung getrennt")
        yield

    llm.first_replies = [stop_first()]
    events = ask(c, chat_id, "Objektpermanenz?")
    assert events[-1] == {"type": "stopped", "message_id": None}
    saved = c.get(f"/api/chats/{chat_id}").json()
    assert (saved["messages"], saved["title"]) == ([], "Neuer Chat")


@pytest.mark.parametrize("server", ["ollama", "openai"])
@pytest.mark.parametrize("outcome", ["length", "empty", "whitespace", "interrupted"])
def test_incomplete_provider_output_never_becomes_a_successful_chat(c, monkeypatch, server, outcome):
    c.put("/api/settings", json={"provider": server, "openai_url": "http://127.0.0.1:1234/v1"})
    monkeypatch.setattr(chat, "get_provider", providers.get_provider)
    monkeypatch.setattr(providers.Ollama, "thinks", lambda *args: False)
    texts = [] if outcome == "empty" else [" \n\t"] if outcome == "whitespace" else ["Objektpermanenz entsteht [1], aber"]
    wire = lines(server, texts,
                 reason="length" if outcome == "length" else "stop", terminal=outcome != "interrupted")
    response = httpx.Response(200, text="\n".join(wire) + "\n")
    monkeypatch.setattr(providers, "_open_stream", lambda *args: (Mock(), response))
    chat_id = new_chat(c)["id"]
    events = ask(c, chat_id, "Was ist Objektpermanenz?")
    assert events[0]["sources"] and events[-1]["type"] == "error"
    assert not any(e["type"] == "done" for e in events)
    saved = c.get(f"/api/chats/{chat_id}").json()
    if outcome in ("empty", "whitespace"):
        assert [e["type"] for e in events] == ["sources", "error"]
        assert saved["messages"] == [] and saved["title"] == "Neuer Chat"
    else:
        assert [e["type"] for e in events] == ["sources", "token", "error"]
        assert [m["role"] for m in saved["messages"]] == ["user", "assistant"]
        answer = saved["messages"][1]
        assert answer["content"] == "Objektpermanenz entsteht [1], aber"
        assert answer["aborted"] == events[-1]["detail"]
        assert answer["sources"] == events[0]["sources"]


def test_warmup_loads_the_model_of_the_area_in_the_background(c, monkeypatch):
    class Now:  # führt den Hintergrund-Thread sofort aus
        def __init__(self, target, args, daemon):
            self.run = lambda: target(*args)

        def start(self):
            self.run()

    loaded = []
    monkeypatch.setattr(chat, "Thread", Now)
    monkeypatch.setattr(chat, "warm_up", lambda settings, model: loaded.append(model))
    c.put("/api/settings", json={"cards_model": "qwen2.5:3b"})
    c.patch(f"/api/folders/{folder(c, 'Sozialpsychologie')}", json={"chat_model": "llama3.2:3b"})

    for body in ({}, {"folder_id": folder(c, "Notizen")}, {"learn": True}):
        assert c.post("/api/warmup", json=body).status_code == 200
    assert loaded == ["qwen2.5:7b", "llama3.2:3b", "qwen2.5:3b"]


def test_warm_up_asks_ollama_with_the_same_context_length(monkeypatch):
    """Andere Kontextlänge als die echte Anfrage = Ollama lädt das Modell noch einmal (gemessen)."""
    sent = []
    def post(url, json, timeout, trust_env, follow_redirects):
        assert trust_env is False and follow_redirects is False
        sent.append((url, json))

    monkeypatch.setattr(providers.httpx, "post", post)
    settings = {"ollama_url": "http://127.0.0.1:11434/", "embed_model": "bge-m3", "provider": "ollama", "num_ctx": 8192}
    providers.warm_up(settings, "qwen2.5:7b")
    assert sent == [
        ("http://127.0.0.1:11434/api/chat", {"model": "qwen2.5:7b", "messages": [], "keep_alive": "30m", "options": {"num_ctx": 8192}}),
        ("http://127.0.0.1:11434/api/embed", {"model": "bge-m3", "input": "x", "keep_alive": "30m"}),
    ]
    sent.clear()
    providers.warm_up({**settings, "provider": "openai"}, "gpt")  # anderer lokaler Chat-Server: nur das Suchmodell
    assert [url for url, _ in sent] == ["http://127.0.0.1:11434/api/embed"]


def test_chats_can_be_listed_renamed_rescoped_and_deleted(c):
    module = folder(c, "Entwicklungspsychologie")
    chat_id = new_chat(c, module)["id"]
    assert c.patch(f"/api/chats/{chat_id}", json={"title": "Piaget lernen"}).json()["title"] == "Piaget lernen"
    moved = c.patch(f"/api/chats/{chat_id}", json={"folder_id": None}).json()
    assert (moved["module_id"], moved["folder_id"], moved["title"]) == (None, None, "Piaget lernen")
    assert [ch["id"] for ch in c.get("/api/chats").json()] == [chat_id]
    assert c.delete(f"/api/chats/{chat_id}").status_code == 200
    assert c.get(f"/api/chats/{chat_id}").status_code == 404


def test_chat_list_shows_last_used_first_with_time_and_model(c):
    module = folder(c, "Entwicklungspsychologie")
    older, newer = new_chat(c, module)["id"], new_chat(c, module)["id"]
    ask(c, older, "Wann entwickelt sich Objektpermanenz?")
    with connect(c.app.state.db_path) as conn:  # die Antwort ist eine Minute jünger als der leere Chat
        conn.execute("UPDATE messages SET created_at = datetime('now', '+1 minute') WHERE chat_id = ?", (older,))
    listed = c.get("/api/chats").json()
    assert [ch["id"] for ch in listed] == [older, newer]
    assert listed[0]["last_model"] == "qwen2.5:7b" and listed[1]["last_model"] is None
    assert listed[0]["last_at"] > listed[1]["last_at"]


def test_deleting_a_module_deletes_its_chats(c):
    module = folder(c, "Sozialpsychologie")
    chat_id = new_chat(c, module)["id"]
    ask(c, chat_id, "Milgram?")
    c.delete(f"/api/folders/{module}")
    assert c.get(f"/api/chats/{chat_id}").status_code == 404


@pytest.mark.usefixtures("telemetry_on")
def test_every_answer_is_counted_without_its_text(c, llm):
    """Nutzungsdaten: Wartezeit, Belege, Neustart, Fehler; Frage und Antwort bleiben draußen."""
    chat_id = new_chat(c)["id"]
    llm.first_replies = [["Das ist 中文"]]
    ask(c, chat_id, "Ab wann gibt es Objektpermanenz?")
    llm.fail_before = ProviderError("Ollama ist nicht erreichbar. Bitte die Ollama-App starten.")
    ask(c, chat_id, "Und Milgram?")

    events = c.get("/api/events").json()
    answers = [e["props"] for e in events if e["name"] == "chat_answer"]
    assert answers[1]["neustart"] and answers[1]["belege"] == 1 and answers[1]["quellen"] > 0
    assert answers[1]["erstes_wort_ms"] >= 0 and not answers[1]["abgebrochen"] and not answers[1]["fehler"]
    assert answers[0]["fehler"] and "erstes_wort_ms" not in answers[0]
    assert {"code": "modell_nicht_erreichbar", "ort": "chat"} in [e["props"] for e in events if e["name"] == "error"]
    assert "Objektpermanenz" not in json.dumps(events, ensure_ascii=False)


@pytest.mark.parametrize("names", [["bindung.pptx"], ["bindung.pptx", "milgram.txt"]])
def test_selected_files_limit_sources_and_follow_up_prompts(c, llm, names):
    files = c.get("/api/tree").json()["files"]
    ids = [f["id"] for f in files if f["name"] in names]
    selected = new_chat(c, file_ids=ids + ids)  # Doppelte IDs sind dieselbe Auswahl.
    assert selected["file_ids"] == sorted(ids)
    for question in ("Objektpermanenz Milgram Fremde Situation?", "Und wann?"):
        sources = ask(c, selected["id"], question)[0]["sources"]
        assert {s["file_id"] for s in sources} == set(ids)
        assert "Objektpermanenz entwickelt sich" not in llm.calls[-1][1][-1]["content"]
    assert c.get(f"/api/chats/{selected['id']}").json()["file_ids"] == sorted(ids)
    assert c.get("/api/chats").json()[0]["file_ids"] == sorted(ids)


def test_file_selection_is_persisted_in_sqlite(c):
    from studirag.db import connect
    from studirag.storage import Store

    file_id = c.get("/api/tree").json()["files"][0]["id"]
    selected = new_chat(c, file_ids=[file_id])
    conn = connect(c.app.state.db_path)
    try:
        assert chat._chat(Store(conn, c.app.state.modules_dir), selected["id"])["file_ids"] == [file_id]
    finally:
        conn.close()


@pytest.mark.parametrize("ids", [[], [0], [-1], [True], ["1"], [1.5]])
def test_invalid_file_selections_are_rejected(c, ids):
    existing = new_chat(c)
    assert c.post("/api/chats", json={"file_ids": ids}).status_code == 422
    assert c.patch(f"/api/chats/{existing['id']}", json={"file_ids": ids}).status_code == 422
    assert c.get(f"/api/chats/{existing['id']}").json()["file_ids"] is None


def test_unknown_and_unindexed_files_cannot_be_selected(c):
    assert c.post("/api/chats", json={"file_ids": [99999]}).status_code == 404
    pending = c.post(
        "/api/files", files=[("files", ("neu.txt", b"Noch nicht eingelesen"))],
        data={"folder_id": folder(c, "Skript")},
    ).json()["ids"][0]
    r = c.post("/api/chats", json={"file_ids": [pending]})
    assert r.status_code == 400 and "noch nicht durchsuchbar" in r.json()["detail"]


def test_selection_must_stay_inside_the_module_or_folder(c):
    files = {f["name"]: f["id"] for f in c.get("/api/tree").json()["files"]}
    module = folder(c, "Entwicklungspsychologie")
    script = folder(c, "Skript")
    for scope, file_id in ((module, files["milgram.txt"]), (script, files["bindung.pptx"])):
        r = c.post("/api/chats", json={"folder_id": scope, "file_ids": [file_id]})
        assert r.status_code == 400 and "Modul oder Ordner" in r.json()["detail"]
    selected = new_chat(c, module, [files["bindung.pptx"]])
    r = c.patch(f"/api/chats/{selected['id']}", json={"title": "Nicht speichern", "folder_id": script})
    assert r.status_code == 400
    saved = c.get(f"/api/chats/{selected['id']}").json()
    assert saved["folder_id"] is None and saved["title"] == "Neuer Chat"


def test_selection_can_be_changed_or_explicitly_cleared(c):
    ids = [f["id"] for f in c.get("/api/tree").json()["files"]]
    selected = new_chat(c, file_ids=[ids[0]])
    changed = c.patch(f"/api/chats/{selected['id']}", json={"file_ids": [ids[1]]}).json()
    assert changed["file_ids"] == [ids[1]]
    assert {s["file_id"] for s in ask(c, selected["id"], "Objektpermanenz?")[0]["sources"]} == {ids[1]}
    assert c.patch(f"/api/chats/{selected['id']}", json={"file_ids": None}).json()["file_ids"] is None
    assert {s["file_id"] for s in ask(c, selected["id"], "Objektpermanenz Milgram?")[0]["sources"]} == set(ids)


def test_deleting_selected_file_never_broadens_scope_even_when_id_is_reused(c, llm, monkeypatch):
    file_id = max(f["id"] for f in c.get("/api/tree").json()["files"])
    selected = new_chat(c, file_ids=[file_id])
    assert c.delete(f"/api/files/{file_id}").status_code == 200
    upload(c, {"Sozialpsychologie/Notizen/ersatz.txt": "Milgram aus einer anderen Datei"})
    assert next(f["id"] for f in c.get("/api/tree").json()["files"] if f["name"] == "ersatz.txt") == file_id
    assert c.get(f"/api/chats/{selected['id']}").json()["file_ids"] == []

    def no_embedding(texts):
        pytest.fail("Leere Dateiauswahl darf weder Suchmodell noch Chatmodell aufrufen.")

    monkeypatch.setattr(c.app.state, "embed", no_embedding)
    events = ask(c, selected["id"], "Milgram?")
    assert events[0]["sources"] == [] and "ausgewählten Dateien" in events[1]["text"]
    assert llm.calls == []


def test_deleting_one_of_several_selected_files_keeps_the_others(c):
    ids = [f["id"] for f in c.get("/api/tree").json()["files"]]
    selected = new_chat(c, file_ids=ids[:2])
    c.delete(f"/api/files/{ids[0]}")
    assert c.get(f"/api/chats/{selected['id']}").json()["file_ids"] == [ids[1]]
    assert {s["file_id"] for s in ask(c, selected["id"], "Objektpermanenz?")[0]["sources"]} == {ids[1]}


def test_selected_file_follows_renames_and_moves_within_scope(c):
    file_id = next(f["id"] for f in c.get("/api/tree").json()["files"] if f["name"] == "piaget.txt")
    selected = new_chat(c, folder(c, "Entwicklungspsychologie"), [file_id])
    assert c.patch(f"/api/files/{file_id}", json={"name": "umbenannt.txt", "folder_id": folder(c, "Folien")}).status_code == 200
    sources = ask(c, selected["id"], "Objektpermanenz?")[0]["sources"]
    assert {s["file_id"] for s in sources} == {file_id}
    assert {s["file"] for s in sources} == {"umbenannt.txt"}


def test_selected_file_moved_outside_scope_does_not_broaden_search(c, llm):
    file_id = next(f["id"] for f in c.get("/api/tree").json()["files"] if f["name"] == "piaget.txt")
    selected = new_chat(c, folder(c, "Skript"), [file_id])
    assert c.patch(f"/api/files/{file_id}", json={"folder_id": folder(c, "Notizen")}).status_code == 200
    events = ask(c, selected["id"], "Objektpermanenz?")
    assert events[0]["sources"] == [] and llm.calls == []


def test_selected_file_pending_reindex_is_not_used(c, llm):
    file_id = c.get("/api/tree").json()["files"][0]["id"]
    selected = new_chat(c, file_ids=[file_id])
    assert c.post(f"/api/files/{file_id}/retry").status_code == 200
    events = ask(c, selected["id"], "Objektpermanenz?")
    assert events[0]["sources"] == [] and llm.calls == []


def test_migration_keeps_existing_chats_and_messages_unrestricted(tmp_path):
    from studirag.db import MIGRATIONS, connect, migrate

    conn = connect(tmp_path / "old.db")
    try:
        for number, sql in enumerate(MIGRATIONS[:-1], start=1):
            conn.executescript(f"{sql}; PRAGMA user_version = {number};")
        conn.execute("INSERT INTO chats (id, title) VALUES (1, 'Vorhandener Chat')")
        conn.execute("INSERT INTO messages (chat_id, role, content) VALUES (1, 'user', 'Alte Frage')")
        conn.commit()
        migrate(conn)
        migrate(conn)  # Ein zweiter Start verändert die Daten nicht.
        assert conn.execute("SELECT title, files_only FROM chats").fetchone()[:] == ("Vorhandener Chat", 0)
        assert conn.execute("SELECT content FROM messages").fetchone()[0] == "Alte Frage"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


def test_nothing_found_ends_the_answer(c, llm):
    """Nach „nichts gefunden“ schrieb qwen2.5:7b mit dem ausführlichen Stil Wissen von außen dazu: das wird abgeschnitten."""
    llm.reply = ["Dazu habe ich in deinen ", "Unterlagen nichts gefunden. Aber ", "§ 823 BGB regelt die Miete."]
    chat_id = new_chat(c)["id"]
    events = ask(c, chat_id, "Was regelt § 823 BGB?")
    assert "".join(e["text"] for e in events if e["type"] == "token") == chat.NOTHING_FOUND
    assert c.get(f"/api/chats/{chat_id}").json()["messages"][1]["content"] == chat.NOTHING_FOUND
    assert events[-1]["type"] == "done"


def test_nothing_found_later_in_the_answer_is_kept(c, llm):
    llm.reply = ["Objektpermanenz entsteht mit acht Monaten [1]. ", "Dazu habe ich in deinen Unterlagen nichts gefunden."]
    events = ask(c, new_chat(c)["id"], "Objektpermanenz und Mond?")
    assert "".join(e["text"] for e in events if e["type"] == "token").endswith("nichts gefunden.")


def test_unread_files_are_named_instead_of_claiming_nothing_is_there(c, llm):
    """Nutzerin 30.12.2026: „nichts gefunden“, obwohl ihr PDF nur noch auf das Einlesen wartete."""
    neu = c.post("/api/folders", json={"name": "Management", "parent_id": folder(c, "Sozialpsychologie")}).json()["id"]
    ids = c.post("/api/files", data={"folder_id": neu, "paths": ["session1.pdf", "film.flv"]},
                 files=[("files", ("x", b"Porter")), ("files", ("x", b"flv"))]).json()["ids"]
    events = ask(c, new_chat(c, neu)["id"], "Was sagt Porter?")
    text = events[1]["text"]
    assert text.startswith("Dazu kann ich noch nichts sagen.") and "1 Datei noch nicht eingelesen" in text.replace("sind ", "")
    assert "1 Datei kann ich in diesem Format nicht" in text and "nichts gefunden" not in text and llm.calls == []
    assert set(ids) == set(c.app.state.indexer.first)  # als Nächstes einlesen

    # Im ganzen Modul gibt es Quellen: Der Hinweis steht nur hinter „nichts gefunden“, nicht hinter einer Antwort
    module = folder(c, "Sozialpsychologie")
    assert "eingelesen" not in "".join(e.get("text", "") for e in ask(c, new_chat(c, module)["id"], "Milgram?"))
    llm.reply = [chat.NOTHING_FOUND]
    chat_id = new_chat(c, module)["id"]
    ask(c, chat_id, "Porter?")
    saved = c.get(f"/api/chats/{chat_id}").json()["messages"][1]["content"]
    assert saved.startswith(f"{chat.NOTHING_FOUND} In diesem Bereich") and "noch nicht eingelesen" in saved


def test_new_topic_in_the_same_chat_is_also_searched_alone(c, llm, monkeypatch):
    """Zusammen mit der vorigen Frage gesucht, verdrängte das alte Thema die richtige Stelle (40 statt 49 von 55)."""
    queries = []
    index = c.app.state.index
    real = index.query
    monkeypatch.setattr(index, "query", lambda text, *a: queries.append(text) or real(text, *a))
    chat_id = new_chat(c)["id"]
    ask(c, chat_id, "Objektpermanenz?")
    sources = ask(c, chat_id, "Milgram?")[0]["sources"]
    assert queries == ["Objektpermanenz?", "Objektpermanenz?\nMilgram?", "Milgram?"]
    assert len({(s["file_id"], s["text"]) for s in sources}) == len(sources) <= chat.SOURCES
