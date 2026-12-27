"""Expliziter YouTube-Import: nur öffentliche Untertitel abrufen, danach lokal weiterarbeiten."""

import math
import re
from html import unescape
from io import BytesIO
from urllib.parse import parse_qs, urlsplit

import requests
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from youtube_transcript_api import CouldNotRetrieveTranscript, YouTubeTranscriptApi

from .api import store
from .notebooks import link, notebook
from .storage import Store, UserError, clean_name

router = APIRouter(prefix="/api/notebooks")
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}\Z")
INPUT_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be", "www.youtube-nocookie.com"}
FETCH_HOSTS = {"youtube.com", "www.youtube.com"}
UNAVAILABLE = (
    "Für dieses Video sind keine Untertitel abrufbar. Sie können fehlen, gesperrt sein oder von YouTube blockiert werden. "
    "Du kannst ein vorhandenes Transkript stattdessen als Textquelle hinzufügen."
)


def video_id(url: str) -> str:
    value = url.strip()
    if any(ord(c) < 32 for c in value) or "\\" in value:
        raise UserError("Bitte einen gültigen YouTube-Video-Link eingeben.")
    if "://" not in value:
        value = "https://" + value
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme not in {"https", "http"} or host not in INPUT_HOSTS or parsed.username is not None
                or parsed.password is not None or parsed.port not in (None, 443 if parsed.scheme == "https" else 80)):
            raise ValueError
        pieces = parsed.path.strip("/").split("/")
        if host in {"youtu.be", "www.youtu.be"} and len(pieces) == 1:
            found = pieces[0]
        elif parsed.path == "/watch" and len(parse_qs(parsed.query).get("v", [])) == 1:
            found = parse_qs(parsed.query)["v"][0]
        elif len(pieces) == 2 and pieces[0] in {"shorts", "embed", "live"}:
            found = pieces[1]
        else:
            raise ValueError
        if not VIDEO_ID.fullmatch(found):
            raise ValueError
    except ValueError:
        raise UserError("Bitte einen gültigen YouTube-Video-Link eingeben; Playlists allein werden nicht unterstützt.") from None
    return found


class YouTubeSession(requests.Session):
    def __init__(self):
        super().__init__()
        self.trust_env = False

    def request(self, method, url, **kwargs):
        try:
            parsed = urlsplit(url)
            permitted = (parsed.scheme == "https" and parsed.hostname in FETCH_HOSTS and parsed.username is None
                         and parsed.password is None and parsed.port in (None, 443) and not parsed.fragment)
        except ValueError:
            permitted = False
        if not permitted:
            raise UserError("Der Untertitel-Abruf wollte eine andere Adresse verwenden und wurde gestoppt.")
        kwargs["allow_redirects"] = False
        kwargs["timeout"] = (5, 25)
        response = super().request(method, url, **kwargs)
        if 300 <= response.status_code < 400:
            response.close()
            raise UserError("YouTube hat den Abruf umgeleitet. Die Weiterleitung wurde nicht geöffnet. Bitte später erneut versuchen.")
        return response


def fetch_transcript(identifier: str):
    try:
        with YouTubeSession() as session:
            available = list(YouTubeTranscriptApi(http_client=session).list(identifier))
            if not available:
                raise UserError(UNAVAILABLE)
            def priority(transcript):
                language = transcript.language_code.split("-")[0]
                return ({"de": 0, "en": 1}.get(language, 2), transcript.is_generated)
            return min(available, key=priority).fetch()
    except CouldNotRetrieveTranscript:
        raise UserError(UNAVAILABLE) from None
    except (KeyError, TypeError, ValueError, AttributeError):
        raise UserError("YouTube hat unlesbare Untertiteldaten geliefert. Bitte später erneut versuchen.") from None
    except requests.RequestException:
        raise UserError("YouTube ist gerade nicht erreichbar. Bitte die Internetverbindung prüfen und später erneut versuchen.") from None


def transcript_text(identifier: str, title: str, transcript) -> str:
    blocks, minute, words, total = [], None, [], 0
    for snippet in transcript:
        if (not isinstance(snippet.text, str) or not isinstance(snippet.start, (int, float))
                or not math.isfinite(snippet.start) or snippet.start < 0):
            raise UserError("YouTube hat unlesbare Untertitel geliefert.")
        text = " ".join(unescape(snippet.text).replace("\x00", "").split())
        if not text:
            continue
        total += len(text)
        if total > 2_000_000:
            raise UserError("Dieses Transkript ist zu lang. Bitte ein kürzeres Video verwenden.")
        current = int(snippet.start) // 60
        if current != minute:
            if words:
                blocks.append(" ".join(words))
            minute, words = current, []
            blocks.append(f"## Zeit {current // 60:02d}:{current % 60:02d}:00")
        words.append(text)
    if not words:
        raise UserError("Die Untertitel dieses Videos enthalten keinen Text.")
    blocks.append(" ".join(words))
    origin = f"https://www.youtube.com/watch?v={identifier}"
    kind = "automatisch erzeugt" if transcript.is_generated else "vom Kanal bereitgestellt"
    return f"# {title}\n\nYouTube: {origin}\n\nUntertitel: {transcript.language_code}, {kind}. Bitte am Original prüfen.\n\n" + "\n\n".join(blocks) + "\n"


class YouTubeIn(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    title: str = Field(default="", max_length=200)


@router.post("/{notebook_id}/youtube")
def import_video(notebook_id: int, body: YouTubeIn, request: Request, s: Store = Depends(store)):
    book = notebook(s, notebook_id, writable=True)
    identifier = video_id(body.url)
    title = clean_name(body.title.strip() or f"YouTube {identifier}")
    origin = f"https://www.youtube.com/watch?v={identifier}"
    allowed = set(s.file_ids_under(book["module_id"]))
    for row in s.conn.execute("SELECT id, name FROM files WHERE source_url = ? ORDER BY id", (origin,)):
        if row["id"] in allowed:
            with s.conn:
                link(s, book, row["id"])
            return {"id": row["id"], "name": row["name"], "reused": True}
    ok = False
    try:
        content = transcript_text(identifier, title, fetch_transcript(identifier))
        ok = True
    finally:
        request.app.state.track("youtube_imported", erfolg=ok)

    def attach(file_id: int):
        link(s, book, file_id)
        s.conn.execute("UPDATE files SET source_url = ? WHERE id = ?", (origin, file_id))

    file_id = s.save_upload(book["module_id"], f"{title} ({identifier}).md", BytesIO(content.encode("utf-8")), on_create=attach)
    request.app.state.indexer.wake()
    return {"id": file_id, "name": s.file(file_id)[0]["name"], "reused": False}
