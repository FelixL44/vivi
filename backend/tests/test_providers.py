"""Modellantworten erst nach bestätigtem Abschluss annehmen; kein echter Modellaufruf."""

import json
import socket
import threading
import time
from unittest.mock import Mock

import httpx
import pytest

from studirag import ollama_peer, providers
from studirag.settings import DEFAULTS


@pytest.fixture(params=["ollama", "openai"])
def model(request, monkeypatch):
    response, client = Mock(status_code=200), Mock()
    monkeypatch.setattr(providers, "_open_stream", lambda *args: (client, response))
    monkeypatch.setattr(providers, "_ollama_post", lambda *args, **kwargs: response)
    monkeypatch.setattr(providers, "_openai_post", lambda *args, **kwargs: response)
    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: response)
    monkeypatch.setattr(providers.Ollama, "thinks", lambda *args: False)
    settings = {**DEFAULTS, "openai_url": "http://127.0.0.1:1234/v1"}
    return request.param, providers.get_provider({**settings, "provider": request.param}), response, client


def lines(kind, texts, reason="stop", terminal=True):
    if kind == "ollama":
        events = [json.dumps({"message": {"content": t}, "done": False}) for t in texts]
        return events + ([json.dumps({"done": True, "done_reason": reason})] if terminal else [])
    events = [f"data: {json.dumps({'choices': [{'delta': {'content': t}, 'finish_reason': None}]})}" for t in texts]
    return events + ([f"data: {json.dumps({'choices': [{'delta': {}, 'finish_reason': reason}]})}", "data: [DONE]"] if terminal else [])


def completion(kind, text, reason="stop"):
    return json.dumps(
        {"message": {"content": text}, "done": True, "done_reason": reason} if kind == "ollama"
        else {"choices": [{"message": {"content": text}, "finish_reason": reason}]}
    )


@pytest.mark.parametrize("reason", ["stop", None])
def test_normal_streams_allow_optional_finish_reason(model, reason):
    kind, provider, response, client = model
    response.iter_lines.return_value = iter(lines(kind, ["Ab acht ", "Monaten [1]."], reason))
    assert list(provider.chat_stream("test", [])) == ["Ab acht ", "Monaten [1]."]
    response.close.assert_called_once()
    client.close.assert_called_once()


@pytest.mark.parametrize("reason", ["length", "max_tokens"])
def test_limited_streams_keep_received_text_but_raise_instead_of_succeeding(model, reason):
    kind, provider, response, client = model
    response.iter_lines.return_value = iter(lines(kind, ["Der Effekt war ", "größer als"], reason))
    tokens = provider.chat_stream("test", [])
    assert next(tokens) == "Der Effekt war " and next(tokens) == "größer als"
    with pytest.raises(providers.ProviderError, match="Ausgabelimit.*unvollständig"):
        next(tokens)
    response.close.assert_called_once()
    client.close.assert_called_once()


def test_text_in_the_final_limited_chunk_is_preserved(model):
    kind, provider, response, _ = model
    response.iter_lines.return_value = iter([
        json.dumps({"message": {"content": "Auch diese letzten Wörter"}, "done": True, "done_reason": "length"})
        if kind == "ollama" else 'data: {"choices": [{"delta": {"content": "Auch diese letzten Wörter"}, "finish_reason": "length"}]}',
    ])
    tokens = provider.chat_stream("test", [])
    assert next(tokens) == "Auch diese letzten Wörter"
    with pytest.raises(providers.ProviderError, match="Ausgabelimit"):
        next(tokens)


def test_leading_whitespace_is_preserved_once_visible_text_arrives(model):
    kind, provider, response, _ = model
    response.iter_lines.return_value = iter(lines(kind, ["\n ", "Hallo", " ", "Welt"]))
    assert "".join(provider.chat_stream("test", [])) == "\n Hallo Welt"


def test_eof_without_completion_marker_is_not_success(model):
    kind, provider, response, client = model
    response.iter_lines.return_value = iter(lines(kind, ["Ein unvollständiger Satz"], terminal=False))
    tokens = provider.chat_stream("test", [])
    assert next(tokens) == "Ein unvollständiger Satz"
    with pytest.raises(providers.ProviderError, match="nicht vollständig übertragen"):
        next(tokens)
    response.close.assert_called_once()
    client.close.assert_called_once()


@pytest.mark.parametrize("text", ["", " \n\t"])
def test_empty_streams_are_rejected(model, text):
    kind, provider, response, _ = model
    response.iter_lines.return_value = iter(lines(kind, [text]))
    with pytest.raises(providers.ProviderError, match="keine Antwort geliefert"):
        list(provider.chat_stream("test", []))


def test_transport_interruption_is_a_readable_provider_error_and_closes_resources(model):
    kind, provider, response, client = model

    def interrupted():
        yield from lines(kind, ["Teilantwort"], terminal=False)
        raise httpx.ReadError("private server details")

    response.iter_lines.return_value = interrupted()
    tokens = provider.chat_stream("test", [])
    assert next(tokens) == "Teilantwort"
    with pytest.raises(providers.ProviderError, match="nicht vollständig übertragen"):
        next(tokens)
    response.close.assert_called_once()
    client.close.assert_called_once()


def test_malformed_stream_is_a_provider_error(model):
    kind, provider, response, client = model
    response.iter_lines.return_value = iter(["{" if kind == "ollama" else "data: {"])
    with pytest.raises(providers.ProviderError, match="keine lesbare Antwort"):
        list(provider.chat_stream("test", []))
    response.close.assert_called_once()
    client.close.assert_called_once()


def test_stream_can_be_closed_early_without_exhausting_it(model):
    kind, provider, response, client = model
    response.iter_lines.return_value = iter(lines(kind, ["Teilantwort", "Weitere Wörter"]))
    tokens = provider.chat_stream("test", [])
    assert next(tokens) == "Teilantwort"
    tokens.close()
    response.close.assert_called_once()
    client.close.assert_called_once()


@pytest.mark.parametrize("reason", ["stop", None])
def test_normal_structured_output_is_returned(model, reason):
    kind, provider, response, _ = model
    response.text = completion(kind, '{"karten": [{"frage": "Wann?", "antwort": "Ab acht Monaten."}]}', reason)
    assert provider.complete_json("test", [], {}) == {"karten": [{"frage": "Wann?", "antwort": "Ab acht Monaten."}]}


@pytest.mark.parametrize("reason", ["length", "max_tokens"])
def test_limited_structured_output_is_rejected_even_when_json_is_valid(model, reason):
    kind, provider, response, _ = model
    response.text = completion(kind, '{"karten": [{"frage": "Wann?", "antwort": "Ein abgeschnittener"}]}', reason)
    with pytest.raises(providers.ProviderError, match="Ausgabelimit.*unvollständig"):
        provider.complete_json("test", [], {})


@pytest.mark.parametrize("text", [None, "", " \n", "{", "null", "[]", "42", '"Text"', "{}"])
def test_empty_or_non_object_structured_output_is_a_provider_error(model, text):
    kind, provider, response, _ = model
    response.text = completion(kind, text)
    with pytest.raises(providers.ProviderError, match="keine lesbare Antwort"):
        provider.complete_json("test", [], {})


def test_ollama_non_streaming_response_must_not_report_unfinished(monkeypatch):
    response = Mock(status_code=200, text='{"done": false, "message": {"content": "{\\"karten\\": []}"}}')
    monkeypatch.setattr(providers, "_ollama_post", lambda *args, **kwargs: response)
    monkeypatch.setattr(providers, "_openai_post", lambda *args, **kwargs: response)
    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: response)
    monkeypatch.setattr(providers.Ollama, "thinks", lambda *args: False)
    with pytest.raises(providers.ProviderError, match="nicht vollständig übertragen"):
        providers.Ollama(DEFAULTS).complete_json("test", [], {})


@pytest.mark.parametrize("reason", ["content_filter", "tool_calls", "function_call"])
def test_non_text_termination_is_not_accepted_as_a_complete_answer(model, reason):
    kind, provider, response, _ = model
    response.text = completion(kind, '{"karten": []}', reason)
    with pytest.raises(providers.ProviderError, match="nicht vollständig ausgegeben"):
        provider.complete_json("test", [], {})


def test_openai_usage_chunks_and_comments_do_not_erase_completion(monkeypatch):
    response, client = Mock(status_code=200), Mock()
    response.iter_lines.return_value = iter([
        ": keepalive", "data:" + json.dumps({"choices": [{"delta": {"content": "Hallo"}, "finish_reason": None}]}),
        'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}',
        'data: {"choices": [], "usage": {"completion_tokens": 1}}',
    ])  # Ein finish_reason reicht auch ohne zusätzliche [DONE]-Zeile.
    monkeypatch.setattr(providers, "_open_stream", lambda *args: (client, response))
    provider = providers.OpenAICompatible({**DEFAULTS, "openai_url": "http://127.0.0.1:1234/v1"})
    assert list(provider.chat_stream("test", [])) == ["Hallo"]


def test_openai_error_event_cannot_be_hidden_by_a_done_marker(monkeypatch):
    response, client = Mock(status_code=200), Mock()
    response.iter_lines.return_value = iter(['data: {"error": {"message": "failure"}}', 'data: [DONE]'])
    monkeypatch.setattr(providers, "_open_stream", lambda *args: (client, response))
    provider = providers.OpenAICompatible({**DEFAULTS, "openai_url": "http://127.0.0.1:1234/v1"})
    with pytest.raises(providers.ProviderError, match="Fehler während der Antwort"):
        list(provider.chat_stream("test", []))


def test_stop_ends_a_request_that_still_waits_for_the_first_word(monkeypatch):
    """Ollama schickt bis zum ersten Wort nichts (Intel-Mac: Minuten); „Stopp“ kommt aus einem anderen Thread."""
    monkeypatch.setattr(providers.Ollama, "thinks", lambda *args: False)
    monkeypatch.setattr(ollama_peer, "owns_connection", lambda *args: True)
    asked, hung_up = threading.Event(), threading.Event()

    def silent_ollama():
        conn, _ = server.accept()
        with conn:
            conn.recv(65536)
            asked.set()
            while conn.recv(65536):
                pass
            hung_up.set()

    with socket.create_server(("127.0.0.1", 0)) as server:
        threading.Thread(target=silent_ollama, daemon=True).start()
        provider = providers.Ollama({**DEFAULTS, "ollama_url": f"http://127.0.0.1:{server.getsockname()[1]}"})
        provider.abort = providers.Abort()
        threading.Thread(target=lambda: asked.wait(5) and provider.abort.stop(), daemon=True).start()
        began = time.monotonic()
        with pytest.raises(providers.ProviderError):
            list(provider.chat_stream("test", [{"role": "user", "content": "Testfrage"}]))
        assert time.monotonic() - began < 5 and hung_up.wait(5)
