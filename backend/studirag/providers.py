"""Die „Hülle“ ums Sprachmodell: lokales Ollama (Standard) und lokale OpenAI-kompatible Server.

Ein weiterer Provider braucht nur eine Klasse mit list_models(), chat_stream() und complete_json() und einen Eintrag in PROVIDERS.
Embeddings laufen immer über Ollama: Beim Indexieren gehen ganze Dokumente an das Modell, die sollen den
Rechner nie verlassen.
"""

import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx

from . import ollama_peer

TIMEOUT = httpx.Timeout(600, connect=5)  # Intel-Mac: Laden + Lesen des Prompts kann Minuten dauern
# Qwen-Modelle rutschen selten ins Chinesische (beim Test 24.10.2026 mitten in einer deutschen Antwort);
# solche Antworten werden verworfen bzw. neu angefangen, in deutschen und englischen Unterlagen kommt die Schrift nicht vor
FOREIGN_SCRIPT = re.compile(r"[　-〿㐀-䶿一-鿿＀-￯]")
SLOW_TIMEOUT = httpx.Timeout(1800, connect=5)  # Antworten ohne Streaming (Karteikarten) kommen erst ganz am Ende
EMBEDDING_FAMILIES = {"bert", "nomic-bert", "xlm-roberta"}  # gehören nicht ins Chat-Modell-Dropdown
# Cloud-Anbieter, denen sie Ordner freigeben kann (folders.freigabe). Pro Anbieter statt pro Modell, weil die Ausschnitte
# an die Firma gehen; der Serverstandort steht im Namen, damit sie danach entscheiden kann (z. B. EU ja, USA nein).
ANBIETER = {"anthropic": "Claude (Anthropic, USA)", "google": "Gemini (Google, USA)", "openai": "ChatGPT (OpenAI, USA)",
            "mistral": "Mistral (EU)"}
# Cloud-Modelle: Vivi-Name → (Anbieter, Modellname der CLI). Fester Präfix, damit kein Ollama-Name verwechselt wird.
CLOUD_MODELS = {
    "claude/opus": ("anthropic", "opus"), "claude/sonnet": ("anthropic", "sonnet"), "claude/haiku": ("anthropic", "haiku"),
    "gemini/pro": ("google", "pro"), "gemini/flash": ("google", "flash"),  # Aliasse der Gemini-CLI: immer das aktuelle Modell
    "chatgpt/standard": ("openai", None),  # Standardmodell der Codex-CLI für ihr ChatGPT-Abo
}
CLOUD = ("Dieses Modell läuft in der Ollama-Cloud, nicht auf diesem Laptop: Ollama würde deine Unterlagen an ollama.com "
         "schicken. Vivi nutzt nur lokale Modelle. Bitte in den Einstellungen ein lokales Modell wählen.")


def is_cloud(name: str, info: dict) -> bool:
    """Ollama-Cloud-Modell? Ollama leitet sie an ollama.com weiter, die Peer-Prüfung sieht nur den lokalen Ollama-Prozess.

    Erkennbar an remote_host/remote_model (in /api/tags und /api/show), zur Sicherheit auch am Namen („…-cloud“).
    """
    return bool(info.get("remote_host") or info.get("remote_model")) or short(name).lower().endswith(("-cloud", ":cloud"))


def cloud_anbieter(model: str | None) -> str | None:
    """Cloud-Anbieter eines CLI-Modells (z. B. „anthropic“), oder None für lokale Modelle."""
    return CLOUD_MODELS[model][0] if model in CLOUD_MODELS else None
INCOMPLETE_REPLY = "Die Antwort wurde nicht vollständig übertragen. Bitte noch einmal versuchen."
EMPTY_REPLY = "Das Modell hat keine Antwort geliefert. Bitte noch einmal versuchen."


class ProviderError(Exception):
    """Modell nicht erreichbar oder Fehler beim Modell; die Meldung sieht die Nutzerin (HTTP 503)."""


class EmbedderUnavailable(ProviderError):
    """Ollama fehlt oder das Embedding-Modell ist nicht geladen; die Indexierung pausiert."""


def local_url(url: str) -> str:
    """Nur Loopback; denselben URL-Parser wie die HTTP-Anfragen verwenden."""
    try:
        parsed = httpx.URL(url)
        if (parsed.scheme in ("http", "https") and parsed.host in ("localhost", "127.0.0.1", "::1")
                and (parsed.port is None or 1 <= parsed.port <= 65535)
                and not parsed.userinfo and not parsed.query and not parsed.fragment):
            # localhost nicht über DNS/hosts auflösen: Dokumente bleiben garantiert an Loopback adressiert.
            return str(parsed.copy_with(host="127.0.0.1" if parsed.host == "localhost" else parsed.host)).rstrip("/")
    except (httpx.InvalidURL, ValueError, TypeError):
        pass
    raise ProviderError("Vivi erlaubt nur Modell-Server auf diesem Laptop. Bitte eine lokale Adresse mit 127.0.0.1, localhost oder [::1] verwenden.")


def short(name: str) -> str:
    return name.removesuffix(":latest")


def loadable(model: str) -> bool:
    """Lässt sich das Modell in Ollama laden? Fachmodelle („felix-…“) gibt es nur lokal (training/)."""
    return not (short(model).startswith("felix-") or cloud_anbieter(model) or is_cloud(model, {}))


def not_installed(model: str) -> str:
    """„nicht installiert“ muss drinbleiben: daran erkennt telemetry.error_code den Fall."""
    if short(model).startswith("felix-"):
        return (f"Das Fachmodell „{model}“ ist in Ollama nicht installiert und lässt sich nicht herunterladen. "
                "Wähle unter Einstellungen → Modelle ein anderes.")
    # „Ist es … eingestellt“: ein nur in diesem Chat gewähltes, inzwischen gelöschtes Modell lädt Vivi nicht
    return (f"Das Modell „{model}“ ist in Ollama nicht installiert. Ist es unter Einstellungen → Modelle eingestellt, lädt Vivi es "
            f"von selbst; den Fortschritt siehst du unten links. Sonst wähle ein anderes oder gib im Terminal ein: ollama pull {model}")


def _ollama_post(url: str, *, json: dict, timeout, trust_env=False, follow_redirects=False):
    with httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False) as client:
        return client.post(url, **ollama_peer.request_options(json))


def _openai_get(url: str, *, headers: dict, timeout):
    with httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False) as client:
        return client.get(url, **ollama_peer.request_options(None, headers=headers, ollama_only=False))


def _openai_post(url: str, *, json: dict, headers: dict, timeout):
    with httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False) as client:
        return client.post(url, **ollama_peer.request_options(json, headers=headers, ollama_only=False))


def ollama_embed(texts: list[str], url: str, model: str) -> list[list[float]]:
    try:
        url = local_url(url)
    except ProviderError as e:
        raise EmbedderUnavailable(str(e)) from None
    if is_cloud(model, {}):  # nur am Namen: ein /api/show je Paket würde das Einlesen bremsen; Cloud-Suchmodelle gibt es nicht
        raise EmbedderUnavailable(CLOUD)
    try:
        r = _ollama_post(f"{url}/api/embed", json={"model": model, "input": texts, "keep_alive": "30m"}, timeout=TIMEOUT, trust_env=False, follow_redirects=False)
    except httpx.TransportError:
        raise EmbedderUnavailable("Ollama ist nicht erreichbar oder die Verbindung konnte nicht bestätigt werden. Bitte die Ollama-App starten.") from None
    if r.status_code == 404:
        raise EmbedderUnavailable(f"Das Modell „{model}“ fehlt in Ollama. Vivi lädt es von selbst, sobald Ollama läuft (Fortschritt unten links).")
    r.raise_for_status()
    return r.json()["embeddings"]


def warm_up(settings: dict, model: str) -> None:
    """Lädt Such- und Sprachmodell in Ollama, bevor die erste Frage kommt (Fehler egal: dann lädt die Frage selbst).

    Das erste Laden kostet sonst bis zu einer Minute (Windows-Test: erste Antwort 50 s, danach 5–7 s).
    num_ctx muss zur echten Anfrage passen, sonst lädt Ollama das Modell noch einmal neu (gemessen).
    """
    try:
        url = local_url(settings["ollama_url"])
    except ProviderError:
        return  # Vorladen darf nie stören; der Konfigurationsfehler steht im Banner.
    calls = []
    if model and settings["provider"] == "ollama" and not is_cloud(model, {}) and not cloud_anbieter(model):  # Cloud-Modell: nicht vorladen
        options = {"num_ctx": settings["num_ctx"]}
        calls.append(("/api/chat", {"model": model, "messages": [], "keep_alive": "30m", "options": options}))
    # Suchmodell erst danach: lädt Ollama das große Modell als zweites, wirft es das kleine wieder hinaus (gemessen)
    calls.append(("/api/embed", {"model": settings["embed_model"], "input": "x", "keep_alive": "30m"}))
    for path, body in calls:
        try:
            httpx.post(f"{url}{path}", json=body, timeout=TIMEOUT, trust_env=False, follow_redirects=False)
        except httpx.HTTPError:
            pass


class Abort:
    """„Stopp“ im Chat: beendet die Anfrage ans Modell aus einem anderen Thread, auch solange sie noch auf das erste
    Wort wartet (auf dem Intel-Mac Minuten). Die Anfrage endet dann mit ProviderError; stopped sagt, warum."""

    def __init__(self):
        self.stopped = False
        self.finished = False  # Antwort zu Ende, ob gestoppt oder nicht
        self._end: Callable[[], object] | None = None
        self._lock = threading.Lock()

    def on(self, end: Callable[[], object]) -> None:
        """end beendet die gerade begonnene Anfrage; sofort, falls „Stopp“ schneller war."""
        with self._lock:
            self._end = end
            stopped = self.stopped
        if stopped:
            end()

    def stop(self) -> None:
        with self._lock:
            self.stopped = True
            end = self._end
        if end:
            end()


def _hang_up(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)  # close() allein weckt den Thread nicht, der gerade auf Daten wartet
    except OSError:
        pass  # Verbindung schon zu


def _open_stream(url: str, body: dict, headers: dict, unreachable: str, abort: Abort | None = None) -> tuple[httpx.Client, httpx.Response]:
    """Startet eine Streaming-Anfrage; Verbindungsfehler werden schon hier zu ProviderError (vor dem ersten Token)."""
    url = local_url(url)
    client = httpx.Client(timeout=TIMEOUT, trust_env=False, follow_redirects=False)
    try:
        options = ollama_peer.request_options(body, headers=headers, ollama_only=url.endswith("/api/chat"),
                                              connected=abort and (lambda sock: abort.on(lambda: _hang_up(sock))))
        return client, client.send(client.build_request("POST", url, **options), stream=True)
    except httpx.TransportError:
        client.close()
        raise ProviderError(unreachable) from None


def _fail(client: httpx.Client, response: httpx.Response) -> str:
    """Liest die Fehlermeldung des Servers und schließt die Verbindung."""
    try:
        body = response.read().decode(errors="replace")
        return json.loads(body).get("error", body) if body.startswith("{") else body
    finally:
        response.close()
        client.close()


def _check_finish(reason: str | None) -> None:
    if reason in ("length", "max_tokens"):
        raise ProviderError("Das Modell hat sein Ausgabelimit erreicht. Die Antwort ist unvollständig. Bitte die Frage oder den Auftrag verkürzen und erneut versuchen.")
    if reason in ("content_filter", "tool_calls", "function_call"):
        raise ProviderError("Das Modell hat die Textantwort nicht vollständig ausgegeben. Bitte noch einmal versuchen.")


class Ollama:
    abort: Abort | None = None  # setzt chat.ask, damit „Stopp“ die Anfrage beenden kann

    def __init__(self, settings: dict):
        self.url, self.settings = local_url(settings["ollama_url"]), settings

    def list_models(self) -> list[str]:
        try:
            response = httpx.get(f"{self.url}/api/tags", timeout=5, trust_env=False, follow_redirects=False)
        except httpx.TransportError:
            raise ProviderError("Ollama ist nicht erreichbar oder die Verbindung konnte nicht bestätigt werden. Bitte die Ollama-App starten.") from None
        if response.status_code != 200:
            raise ProviderError(f"Ollama meldet einen Fehler (HTTP {response.status_code}).")
        models = response.json()["models"]
        return sorted(
            short(m["name"]) for m in models
            if m.get("details", {}).get("family") not in EMBEDDING_FAMILIES and not is_cloud(m["name"], m)
        )

    def thinks(self, model: str) -> bool:
        """Kann das Modell „denken“ (z. B. qwen3)? Manche denken immer, auch mit think=false.

        Läuft vor jeder Chat-/Lernanfrage und bricht bei Cloud-Modellen ab, bevor Inhalte rausgehen. Lässt sich das
        Modell nicht prüfen, wird auch nichts gesendet.
        """
        if is_cloud(model, {}):
            raise ProviderError(CLOUD)
        try:
            response = httpx.post(f"{self.url}/api/show", json={"model": model}, timeout=10, trust_env=False, follow_redirects=False)
            info = response.json() if response.status_code == 200 else {}  # 404 = nicht installiert, meldet die Anfrage selbst
        except (httpx.HTTPError, ValueError):
            raise ProviderError("Ollama ist nicht erreichbar, das Modell ließ sich nicht prüfen. Bitte die Ollama-App starten.") from None
        if not isinstance(info, dict):
            info = {}
        if is_cloud(model, info):
            raise ProviderError(CLOUD)
        return "thinking" in info.get("capabilities", [])

    def chat_stream(self, model: str, messages: list[dict]) -> Iterator[str]:
        self.thinks(model)  # bricht bei Cloud-Modellen ab, bevor Inhalte rausgehen
        body = {
            "model": model,
            "messages": messages,
            "stream": True,
            # Nie denken lassen: Ollama 0.40 hält sich bei qwen3.5 sauber an think=false (keine Gedanken in der Antwort,
            # 77 statt 747 Tokens, 12.12.2026). Bis dahin stand hier think=true, weil qwen3:4b unter älterem Ollama
            # seine Gedanken trotz false in die Antwort schrieb; ein trotzdem geliefertes „thinking“ wird unten verworfen.
            "think": False,
            "keep_alive": "30m",  # Modell bleibt geladen; Neuladen kostet auf dem Intel-Mac viele Sekunden
            "options": {"temperature": self.settings["temperature"], "num_ctx": self.settings["num_ctx"]},
        }
        client, response = _open_stream(
            f"{self.url}/api/chat", body, {}, f"Ollama ist nicht erreichbar ({self.url}). Bitte die Ollama-App starten.", self.abort
        )
        if response.status_code == 404:
            _fail(client, response)
            raise ProviderError(not_installed(model))
        if response.status_code != 200:
            raise ProviderError(f"Ollama meldet einen Fehler: {_fail(client, response)}")

        def tokens():
            finished = has_text = False
            pending = ""  # Leerraum vor dem ersten Wort noch nicht als Antwort speichern.
            try:
                for line in response.iter_lines():
                    if not line:
                        continue
                    data = _parse_json(line)
                    if "error" in data:  # z. B. zu wenig Arbeitsspeicher mitten in der Antwort
                        raise ProviderError(f"Ollama meldet einen Fehler: {data['error']}")
                    if text := (data.get("message") or {}).get("content"):  # message.thinking wird nicht gezeigt
                        pending += text
                        if has_text or pending.strip():
                            has_text = True
                            text, pending = pending, ""
                            yield text
                    if data.get("done"):
                        _check_finish(data.get("done_reason"))
                        finished = True
                        break
                if not finished:
                    raise ProviderError(INCOMPLETE_REPLY)
                if not has_text:
                    raise ProviderError(EMPTY_REPLY)
            except httpx.TransportError:
                raise ProviderError(INCOMPLETE_REPLY) from None
            finally:
                response.close()
                client.close()

        return tokens()

    def complete_json(self, model: str, messages: list[dict], schema: dict) -> dict:
        """Antwort im vorgegebenen JSON-Schema (Ollama erzwingt das Format beim Erzeugen)."""
        self.thinks(model)  # bricht bei Cloud-Modellen ab, bevor Inhalte rausgehen
        body = {
            "model": model,
            "messages": messages,
            "stream": False,
            "think": False,  # wie chat_stream
            "format": schema,
            "keep_alive": "30m",
            "options": {"temperature": self.settings["temperature"], "num_ctx": self.settings["num_ctx"]},
        }
        try:
            r = _ollama_post(f"{self.url}/api/chat", json=body, timeout=SLOW_TIMEOUT, trust_env=False, follow_redirects=False)
        except httpx.TransportError:
            raise ProviderError(f"Ollama ist nicht erreichbar ({self.url}). Bitte die Ollama-App starten.") from None
        if r.status_code == 404:
            raise ProviderError(not_installed(model))
        if r.status_code != 200:
            raise ProviderError(f"Ollama meldet einen Fehler: {r.text[:300]}")
        data = _parse_json(r.text)
        _check_finish(data.get("done_reason"))
        if data.get("done") is False:
            raise ProviderError(INCOMPLETE_REPLY)
        return _parse_json((data.get("message") or {}).get("content"))


def _parse_json(text: str | None) -> dict:
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        raise ProviderError("Das Modell hat keine lesbare Antwort geliefert. Bitte noch einmal versuchen.") from None
    if not isinstance(data, dict) or not data:
        raise ProviderError("Das Modell hat keine lesbare Antwort geliefert. Bitte noch einmal versuchen.")
    return data


class OpenAICompatible:
    abort: Abort | None = None

    def __init__(self, settings: dict):
        if not settings["openai_url"]:
            raise ProviderError("Bitte in den Einstellungen die Adresse des Servers eintragen (meist mit /v1 am Ende).")
        self.url, self.settings = local_url(settings["openai_url"]), settings
        # Ollamas eigene /v1-Schnittstelle nur über den Ollama-Provider: nur dort prüft Vivi Cloud-Modelle per /api/show
        # und den annehmenden Prozess (ollama_peer). Über /v1 könnte ein Cloud-Modell Unterlagen an ollama.com geben.
        try:
            ollama = httpx.URL(local_url(settings["ollama_url"]))
        except ProviderError:
            ollama = None
        own = httpx.URL(self.url)
        if ollama is not None and own.port == ollama.port:  # beide sind per local_url Loopback: gleicher Port = Ollama (auch [::1] vs. 127.0.0.1)
            raise ProviderError("Diese Adresse ist Ollama. Bitte bei „Wo läuft das Modell?“ die Option „Ollama auf diesem Laptop“ wählen: "
                                "nur dort kann Vivi Cloud-Modelle zuverlässig erkennen und ablehnen.")
        self.headers = {"Authorization": f"Bearer {settings['openai_api_key']}"} if settings["openai_api_key"] else {}

    def _error(self, status: int, detail: str) -> ProviderError:
        if status in (401, 403):
            return ProviderError("Der Server hat die Anmeldung abgelehnt. Bitte den API-Schlüssel prüfen.")
        if status == 404:
            return ProviderError("Adresse oder Modell nicht gefunden. Die Adresse endet meist auf /v1.")
        return ProviderError(f"Der Server meldet einen Fehler: {detail}")

    def list_models(self) -> list[str]:
        try:
            r = _openai_get(f"{self.url}/models", headers=self.headers, timeout=10)
        except httpx.TransportError:
            raise ProviderError(f"Der Server unter {self.url} ist nicht erreichbar.") from None
        if r.status_code != 200:
            raise self._error(r.status_code, r.text)
        return sorted(m["id"] for m in r.json()["data"] if not is_cloud(m["id"], m))

    def chat_stream(self, model: str, messages: list[dict]) -> Iterator[str]:
        if is_cloud(model, {}):  # nur am Namen: fremde Server kennen kein /api/show
            raise ProviderError(CLOUD)
        body = {"model": model, "messages": messages, "stream": True, "temperature": self.settings["temperature"]}
        client, response = _open_stream(
            f"{self.url}/chat/completions", body, self.headers, f"Der Server unter {self.url} ist nicht erreichbar.", self.abort
        )
        if response.status_code != 200:
            raise self._error(response.status_code, _fail(client, response))

        def tokens():
            finished = has_text = False
            pending = ""
            try:
                for line in response.iter_lines():  # Server-Sent Events: „data: {…}“, Ende mit „data: [DONE]“
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        finished = True
                        break
                    data = _parse_json(payload)
                    if "error" in data:
                        raise ProviderError("Der Server meldet einen Fehler während der Antwort. Bitte noch einmal versuchen.")
                    choices = data.get("choices") or [{}]
                    if text := (choices[0].get("delta") or {}).get("content"):
                        pending += text
                        if has_text or pending.strip():
                            has_text = True
                            text, pending = pending, ""
                            yield text
                    reason = choices[0].get("finish_reason")
                    _check_finish(reason)
                    if reason is not None:
                        finished = True
                        break
                if not finished:
                    raise ProviderError(INCOMPLETE_REPLY)
                if not has_text:
                    raise ProviderError(EMPTY_REPLY)
            except httpx.TransportError:
                raise ProviderError(INCOMPLETE_REPLY) from None
            finally:
                response.close()
                client.close()

        return tokens()


    def complete_json(self, model: str, messages: list[dict], schema: dict) -> dict:
        if is_cloud(model, {}):
            raise ProviderError(CLOUD)
        body = {
            "model": model,
            "messages": messages,
            "temperature": self.settings["temperature"],
            "response_format": {"type": "json_schema", "json_schema": {"name": "antwort", "schema": schema}},
        }
        try:
            r = _openai_post(f"{self.url}/chat/completions", json=body, headers=self.headers, timeout=SLOW_TIMEOUT)
        except httpx.TransportError:
            raise ProviderError(f"Der Server unter {self.url} ist nicht erreichbar.") from None
        if r.status_code != 200:
            raise self._error(r.status_code, r.text[:300])
        choice = (_parse_json(r.text).get("choices") or [{}])[0]
        _check_finish(choice.get("finish_reason"))
        return _parse_json((choice.get("message") or {}).get("content"))


CLI_MISSING = "Claude ist auf diesem Laptop nicht eingerichtet. Bitte Claude Code installieren und mit „claude“ im Terminal anmelden."
CLI_LOGIN = "Claude ist nicht angemeldet. Bitte im Terminal „claude“ starten und anmelden."
CLI_LIMIT = "Dein Claude-Kontingent ist gerade aufgebraucht. Bitte später noch einmal versuchen oder ein lokales Modell wählen."
CLI_ONLY_CHAT = "Claude ist in Vivi nur für den Chat freigeschaltet. Karteikarten, Glossar und Abfragen laufen lokal."
CLI_WORKDIR = Path(tempfile.gettempdir()) / "vivi-cli"  # leer: dort findet die CLI keine CLAUDE.md und keine Dateien


class CliProvider:
    """Cloud-Modell über eine installierte Anbieter-CLI mit deren eigener Anmeldung (Abo). Nur Chat.

    Ausschnitte bekommt sie nur aus für ihren Anbieter freigegebenen Ordnern (search.search anbieter=…).
    Die CLIs sind Agenten: jede Unterklasse muss Werkzeuge, Kontextdateien und Sitzungsspeicher abschalten, sonst
    könnten sie ~/StudiRAG selbst lesen. Systemprompt per Datei (0600), Frage + Quellen per stdin: nichts in argv.
    """

    abort: Abort | None = None
    anbieter = ""
    exe_name = ""
    label = ""  # „Gemini“: steht in den festen Fehlermeldungen, telemetry.error_code ordnet sie darüber zu

    def __init__(self, settings: dict | None = None):
        self.exe = shutil.which(self.exe_name)

    @property
    def missing(self) -> str:
        return f"{self.label} ist auf diesem Laptop nicht eingerichtet. Bitte unter Einstellungen → Verbindungen einrichten."

    @property
    def login(self) -> str:
        return f"{self.label} ist nicht angemeldet. Bitte unter Einstellungen → Verbindungen anmelden."

    @property
    def limit(self) -> str:
        return f"Dein {self.label}-Kontingent ist gerade aufgebraucht. Bitte später noch einmal versuchen oder ein lokales Modell wählen."

    def logged_in(self) -> bool:
        raise NotImplementedError

    def command(self, model: str, system_file: str) -> tuple[list[str], dict | None]:
        """(argv, env); env None = wie Vivi."""
        raise NotImplementedError

    def read(self, event: dict, state: dict) -> Iterator[str]:
        """Text aus einem Ereignis der CLI; setzt state["done"] am Ende, wirft ProviderError mit fester Meldung."""
        raise NotImplementedError

    def cleanup(self, started: float) -> None:
        """Nach jedem Aufruf: was die CLI trotz allem lokal mitgeschrieben hat, wieder entfernen."""

    def error(self, status: int | None, text: str) -> ProviderError:
        """Feste Meldung aus Status/Fehlertext der CLI; der Text selbst erscheint nie (kann Pfade, Inhalte enthalten)."""
        text = text.lower()
        if status == 429 or any(w in text for w in ("429", "quota", "rate limit", "resource_exhausted", "usage limit")):
            return ProviderError(self.limit)
        if status in (401, 403) or any(w in text for w in ("401", "403", "login", "log in", "auth", "credential", "unauthenticated")):
            return ProviderError(self.login)
        return ProviderError(f"{self.label} meldet einen Fehler{f' (HTTP {status})' if status else ''}. Bitte noch einmal versuchen.")

    def list_models(self) -> list[str]:
        return [m for m, (anbieter, _) in CLOUD_MODELS.items() if anbieter == self.anbieter] if self.logged_in() else []

    def complete_json(self, model: str, messages: list[dict], schema: dict) -> dict:
        raise ProviderError(f"{self.label} ist in Vivi nur für den Chat freigeschaltet. Karteikarten, Glossar und Abfragen laufen lokal.")

    def chat_stream(self, model: str, messages: list[dict]) -> Iterator[str]:
        if not self.exe:
            raise ProviderError(self.missing)
        if CLOUD_MODELS.get(model, ("",))[0] != self.anbieter:
            raise ProviderError(not_installed(model))
        CLI_WORKDIR.mkdir(mode=0o700, exist_ok=True)
        started = time.time()
        system = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", dir=CLI_WORKDIR, delete=False)
        with system:
            system.write("\n\n".join(m["content"] for m in messages if m["role"] == "system"))
        prompt = "\n\n".join(m["content"] for m in messages if m["role"] != "system")
        try:
            cmd, env = self.command(model, system.name)
            # stderr verworfen: Fehler kommen als Ereignis; ein voller stderr-Puffer würde sonst blockieren
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    cwd=CLI_WORKDIR, env=env, text=True, encoding="utf-8")
            proc.stdin.write(prompt)
            proc.stdin.close()
        except OSError:
            os.unlink(system.name)
            raise ProviderError(self.missing) from None
        watchdog = threading.Timer(TIMEOUT.read, proc.kill)  # hängt die CLI, endet die Antwort wie bei Ollama
        watchdog.start()
        if self.abort:
            self.abort.on(proc.kill)

        def tokens():
            state = {"done": False, "has_text": False}
            try:
                for line in proc.stdout:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    for text in self.read(event, state):
                        if state["has_text"] or text.strip():  # Leerraum vor dem ersten Wort nicht als Antwort
                            state["has_text"] = True
                            yield text
                    if state["done"]:
                        break
                if not state["done"]:
                    if state.get("error_text") is not None:
                        raise self.error(None, state["error_text"])
                    raise ProviderError(self.limit if state.get("limited") else INCOMPLETE_REPLY)
                if not state["has_text"]:
                    raise ProviderError(EMPTY_REPLY)
            finally:
                watchdog.cancel()
                if proc.poll() is None:
                    proc.kill()  # abgebrochen (Browser zu, Chinesisch-Neustart) oder fertig gelesen
                proc.wait()
                proc.stdout.close()
                os.unlink(system.name)
                self.cleanup(started)

        return tokens()


class ClaudeCLI(CliProvider):
    """Claude über die Claude-Code-CLI (wie T3 Code/OpenCode).

    Geprüft 13.12.2026 (Claude Code 2.1.322): tools/mcp_servers leer, CLAUDE.md eines Elternordners wird mit
    --setting-sources "" nicht gelesen. --bare ginge nicht: liest dann nur ANTHROPIC_API_KEY, nicht das Abo-Login.
    """

    anbieter, exe_name, label = "anthropic", "claude", "Claude"
    missing, login, limit = CLI_MISSING, CLI_LOGIN, CLI_LIMIT

    def logged_in(self) -> bool:
        if not self.exe:
            return False
        try:
            out = subprocess.run([self.exe, "auth", "status", "--json"], capture_output=True, text=True, timeout=15)
            return bool(json.loads(out.stdout).get("loggedIn"))
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return False

    def complete_json(self, model: str, messages: list[dict], schema: dict) -> dict:
        raise ProviderError(CLI_ONLY_CHAT)

    def command(self, model: str, system_file: str) -> tuple[list[str], dict | None]:
        return [
            self.exe, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--tools", "", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--no-session-persistence", "--setting-sources", "", "--system-prompt-file", system_file,
            "--model", CLOUD_MODELS[model][1],
        ], {**os.environ, "CLAUDE_CODE_DISABLE_FILE_MENTIONS": "1"}  # fmt: skip

    def read(self, event: dict, state: dict) -> Iterator[str]:
        kind = event.get("type")
        if kind == "stream_event":
            e = event.get("event") or {}
            delta = e.get("delta") or {}
            if e.get("type") == "content_block_delta" and delta.get("type") == "text_delta" and delta.get("text"):
                yield delta["text"]  # Gedanken (thinking_delta) werden verworfen
        elif kind == "rate_limit_event":
            state["limited"] = (event.get("rate_limit_info") or {}).get("status") == "rejected"
        elif kind == "result":
            if event.get("is_error"):
                if state.get("limited"):
                    raise ProviderError(CLI_LIMIT)
                raise self.error(event.get("api_error_status"), str(event.get("result", "")))
            _check_finish(event.get("stop_reason"))
            state["done"] = True


def _own_profile(name: str, links: dict[Path, str]) -> Path:
    """Eigenes, leeres CLI-Profil (0700) im Temp-Ordner; nur die Anmeldedateien zeigen auf die echten.

    So lesen Gemini/Codex keine globalen Kontextdateien (GEMINI.md, AGENTS.md), Skills, Erweiterungen und MCP-Server
    der Nutzerin. Verlinkt statt kopiert: erneuert die CLI ihr Token, landet es in der echten Datei.
    """
    home = Path(tempfile.gettempdir()) / name
    home.mkdir(mode=0o700, exist_ok=True)
    for real, inside in links.items():
        link = home / inside
        link.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if link.is_symlink() or link.exists():
            link.unlink()
        if real.exists():
            link.symlink_to(real)
    return home


# Gemini-CLI: jede Werkzeugnutzung verbieten. Globale deny-Regeln nehmen die Werkzeuge ganz aus der Anfrage.
GEMINI_DENY_ALL = '[[rule]]\ntoolName = "*"\ndecision = "deny"\npriority = 999\n'
GEMINI_SETTINGS = {
    "security": {"auth": {"selectedType": "oauth-personal"}, "folderTrust": {"enabled": False}},
    # Kontextdatei mit einem Namen, den es nicht gibt; keine Suche in Elternordnern, kein Ordnerbaum in der Anfrage
    "context": {"fileName": ["VIVI_KEIN_KONTEXT.md"], "memoryBoundaryMarkers": [], "includeDirectoryTree": False},
    "telemetry": {"enabled": False}, "privacy": {"usageStatisticsEnabled": False},
    "general": {"checkpointing": {"enabled": False}},
}


class GeminiCLI(CliProvider):
    """Gemini über die Gemini-CLI mit ihrem Google-Konto.

    Geprüft 19.12.2026 (Gemini CLI 0.74.1) gegen einen lokalen Fake-Server (GOOGLE_GEMINI_BASE_URL), Anfrage
    mitgeschnitten: Systemanweisung = nur Vivis Prompt (GEMINI_SYSTEM_MD ersetzt den eingebauten), functionDeclarations
    leer (--admin-policy, deny "*"), keine GEMINI.md aus dem Elternordner oder ~/.gemini, kein Ordnerbaum, Datei im
    Elternordner nicht gelesen. Grenzen: Systemeinstellungen per GEMINI_CLI_SYSTEM_SETTINGS_PATH nimmt die CLI nur von
    root, deshalb eigenes Profil (GEMINI_CLI_HOME). Liegt eine Admin-Policy in den Systemordnern, ignoriert die CLI
    --admin-policy (dann gälte deren Regel). Sitzungen schreibt die CLI immer mit: cleanup löscht sie.
    """

    anbieter, exe_name, label = "google", "gemini", "Gemini"

    @staticmethod
    def _real() -> Path:
        return Path.home() / ".gemini"

    def logged_in(self) -> bool:
        return bool(self.exe) and (self._real() / "oauth_creds.json").exists()

    def command(self, model: str, system_file: str) -> tuple[list[str], dict | None]:
        home = _own_profile("vivi-gemini", {self._real() / f: f".gemini/{f}" for f in ("oauth_creds.json", "google_accounts.json")})
        (home / ".gemini/settings.json").write_text(json.dumps(GEMINI_SETTINGS), encoding="utf-8")
        policy = home / "deny-all.toml"
        policy.write_text(GEMINI_DENY_ALL, encoding="utf-8")
        env = {**os.environ, "GEMINI_CLI_HOME": str(home), "GEMINI_SYSTEM_MD": system_file}
        return [
            self.exe, "-p", "", "--output-format", "stream-json", "--model", CLOUD_MODELS[model][1],
            "--admin-policy", str(policy), "--allowed-mcp-server-names", "vivi-keine", "--extensions", "none",
        ], env  # fmt: skip

    def read(self, event: dict, state: dict) -> Iterator[str]:
        kind = event.get("type")
        if kind == "message" and event.get("role") == "assistant" and isinstance(event.get("content"), str):
            yield event["content"]
        elif kind == "result":
            if event.get("status") != "success":
                err = event.get("error") or {}
                raise self.error(err.get("code") if isinstance(err.get("code"), int) else None, str(err.get("message", "")))
            state["done"] = True

    def cleanup(self, started: float) -> None:
        home = Path(tempfile.gettempdir()) / "vivi-gemini" / ".gemini"
        for d in ("tmp", "history"):  # mitgeschriebene Sitzungen (Frage + Quellen)
            shutil.rmtree(home / d, ignore_errors=True)
        # Fehlerberichte der CLI enthalten die ganze Anfrage
        for f in Path(tempfile.gettempdir()).glob("gemini-client-error-*.json"):
            try:
                if f.stat().st_mtime >= started - 1:
                    f.unlink()
            except OSError:
                pass


# Codex: alle Werkzeuge aus, die lesen, ausführen, browsen oder nachladen könnten (Namen aus „codex features list“)
CODEX_DISABLE = ("shell_tool", "unified_exec", "view_image", "image_generation", "browser_use", "browser_use_external",
                 "computer_use", "apps", "plugins", "multi_agent", "goals", "sleep_tool", "hooks", "memories",
                 "tool_suggest", "in_app_browser", "remote_plugin", "skill_mcp_dependency_install")
CODEX_CONFIG = ('web_search="disabled"', "project_doc_max_bytes=0", 'approval_policy="never"',
                "include_permissions_instructions=false", "include_apps_instructions=false",
                "include_collaboration_mode_instructions=false", "include_environment_context=false",
                "skills.bundled.enabled=false", "features.tool_search=false", 'model_reasoning_effort="low"')


class CodexCLI(CliProvider):
    """ChatGPT über die Codex-CLI mit ihrem ChatGPT-Abo.

    Geprüft 19.12.2026 (codex-cli 0.179.0) gegen einen lokalen Fake-Server (eigener model_provider), Anfrage
    mitgeschnitten: Eingabe = nur Vivis Prompt + Frage; keine AGENTS.md, keine Skills, keine Umgebungsangaben.
    Übrig bleiben die Werkzeuge apply_patch (schreibt nur; die read-only-Sandbox verbietet das, Rückfragen gibt es mit
    approval_policy never nicht) und tool_search (findet nur „message_user“). Keine Shell, kein Dateilesen.
    --ephemeral: keine Sitzungsdateien. Unbekannte Schalter lässt die CLI scheitern (fail closed).
    Eigenes HOME/CODEX_HOME, weil Skills aus ~/.agents und AGENTS.md aus ~/.codex sonst mitgingen.
    """

    anbieter, exe_name, label = "openai", "codex", "ChatGPT"

    @staticmethod
    def _real() -> Path:
        return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")

    def logged_in(self) -> bool:
        if not self.exe:
            return False
        try:
            out = subprocess.run([self.exe, "login", "status"], capture_output=True, text=True, timeout=15)
            return out.returncode == 0 and "not logged in" not in (out.stdout + out.stderr).lower()
        except (OSError, subprocess.TimeoutExpired):
            return False

    def command(self, model: str, system_file: str) -> tuple[list[str], dict | None]:
        home = _own_profile("vivi-codex", {self._real() / "auth.json": ".codex/auth.json"})
        env = {**os.environ, "HOME": str(home), "CODEX_HOME": str(home / ".codex")}
        cmd = [self.exe, "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
               "--sandbox", "read-only", "--no-subagents"]
        for feature in CODEX_DISABLE:
            cmd += ["--disable", feature]
        for setting in (*CODEX_CONFIG, f"model_instructions_file={json.dumps(system_file)}"):
            cmd += ["-c", setting]
        if CLOUD_MODELS[model][1]:
            cmd += ["--model", CLOUD_MODELS[model][1]]
        return cmd, env

    def read(self, event: dict, state: dict) -> Iterator[str]:
        kind = event.get("type")
        item = event.get("item") or {}
        if kind in ("item.updated", "item.completed") and item.get("type") == "agent_message":
            text = str(item.get("text") or "")
            sent = state.setdefault("sent", {})
            done = sent.get(item.get("id"), "")
            if text.startswith(done) and len(text) > len(done):  # nur der neue Teil, falls die CLI Zwischenstände schickt
                sent[item.get("id")] = text
                yield text[len(done):]
        elif kind == "turn.completed":
            state["done"] = True
        elif kind == "error":  # kann auch ein Hinweis auf einen neuen Versuch sein; zählt erst, wenn die Runde scheitert
            state["error_text"] = str(event.get("message") or "")
        elif kind == "turn.failed":
            raise self.error(None, str((event.get("error") or {}).get("message") or state.get("error_text") or ""))


PROVIDERS = {"ollama": Ollama, "openai": OpenAICompatible}
CLOUD_PROVIDERS = {"anthropic": ClaudeCLI, "google": GeminiCLI, "openai": CodexCLI}


def get_provider(settings: dict):
    return PROVIDERS[settings["provider"]](settings)
