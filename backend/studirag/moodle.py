"""Moodle verbinden und neue Dateien der Kurse in die zugeordneten Module holen (nur auf ihren Klick).

Übernommen und angepasst aus dem Moodle-MCP von EmreAI (github.com/EmreAI/claude-mcp, mit Einverständnis, 16.12.2026):
Anmeldung wie die offizielle Moodle-App (launch.php → moodlemobile://token=…), Web-Service-Aufrufe, Downloads über
webservice/pluginfile.php. Hinaus geht nur der Token an genau die eingetragene Moodle-Adresse; keine lokalen Inhalte.
"""

import base64
import hashlib
import logging
import re
import secrets
import tempfile
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .api import store
from .search import _folder_in
from .settings import load, save
from .storage import Conflict, NotFound, Store, UserError, clean_name

# httpx protokolliert Adressen, und Download-Adressen tragen den Token: nie ins Vivi.log (landet unter Einstellungen → „Protokoll“)
logging.getLogger("httpx").setLevel(logging.WARNING)

router = APIRouter(prefix="/api")
# Seiten statt Dateien (und Foren, Tests …): die liest man in Moodle, Vivi holt nur Dateien
NOT_MATERIALS = {"page", "book", "url", "label", "forum", "quiz", "lesson", "glossary", "wiki", "assign", "choice", "feedback"}
MAX_BYTES = 300 * 1024 * 1024  # shortcut: größere Dateien (meist Videos) überspringen; falls sie die braucht, Grenze in den Einstellungen
EXPIRED = "Die Moodle-Anmeldung ist abgelaufen. Bitte unter Einstellungen → Verbindungen → Moodle neu anmelden."


def _client() -> httpx.Client:
    # ohne Umgebungs-Proxies und Weiterleitungen: der Token geht genau an die eingetragene Moodle-Adresse
    return httpx.Client(timeout=httpx.Timeout(120, connect=15), trust_env=False, follow_redirects=False)


def site_url(raw: str) -> str:
    """„moodle.univie.ac.at/my/“ → „https://moodle.univie.ac.at“; nur https, ohne Anmeldedaten und Abfrage."""
    raw = raw.strip()
    if "://" not in raw:
        raw = "https://" + raw
    parts = urlsplit(raw)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.port not in (None, 443):
        raise UserError("Bitte die Moodle-Adresse deiner Uni eintragen, z. B. moodle.univie.ac.at.")
    path = re.sub(r"/(my|login|course|admin)(/.*)?$|/index\.php$", "", parts.path).rstrip("/")
    return urlunsplit(("https", parts.hostname, path, "", ""))


def launch_url(url: str, passport: str) -> str:
    # confirmed=1: Moodle zeigt eine Seite mit „Weiter“-Link (moodlemobile://token=…) statt die App zu öffnen
    query = urlencode({"service": "moodle_mobile_app", "passport": passport, "urlscheme": "moodlemobile", "confirmed": 1})
    return f"{url}/admin/tool/mobile/launch.php?{query}"


def decode_link(pasted: str) -> tuple[str, str]:
    """moodlemobile://token=<base64 von signatur:::token[:::privatetoken]> → (signatur, token)."""
    pasted = pasted.strip().strip("'\"")
    if "token=" not in pasted:
        raise UserError("Das ist nicht der Link hinter „Weiter“. Bitte Rechtsklick auf „Weiter“ → Link kopieren.")
    encoded = unquote(pasted.split("token=", 1)[1]).split("&")[0].split()[0]
    encoded += "=" * (-len(encoded) % 4)
    try:
        signature, token = base64.b64decode(encoded).decode().split(":::")[:2]
    except ValueError:
        raise UserError("Der Link ist unvollständig. Bitte noch einmal ganz kopieren.") from None
    if not re.fullmatch(r"[A-Za-z0-9]{16,128}", token):
        raise UserError("Der Link ist unvollständig. Bitte noch einmal ganz kopieren.")
    return signature, token


def _flatten(params: dict, prefix: str = "") -> list[tuple[str, str]]:
    """Wie Moodle verschachtelte Werte erwartet: courseids[0]=1."""
    out = []
    for key, value in params.items():
        name = f"{prefix}[{key}]" if prefix else str(key)
        if isinstance(value, (list, tuple)):
            out += _flatten(dict(enumerate(value)), name)
        elif value is not None:
            out.append((name, str(value)))
    return out


def call(client: httpx.Client, url: str, token: str, function: str, **params):
    """Ein Web-Service-Aufruf; Token im Formular, nicht in der Adresse. Feste deutsche Meldungen statt Moodle-Text."""
    try:
        form = urlencode([("wstoken", token), ("wsfunction", function), ("moodlewsrestformat", "json"), *_flatten(params)])
        r = client.post(f"{url}/webservice/rest/server.php", content=form,
                        headers={"Content-Type": "application/x-www-form-urlencoded"})
    except httpx.HTTPError:
        raise UserError("Moodle ist nicht erreichbar. Ist der Laptop online?") from None
    if r.status_code != 200:
        raise UserError(f"Moodle antwortet nicht wie erwartet (Fehler {r.status_code}).")
    try:
        data = r.json()
    except ValueError:
        raise UserError("Moodle antwortet nicht wie erwartet. Stimmt die Adresse?") from None
    if isinstance(data, dict) and "exception" in data:
        if data.get("errorcode") in ("invalidtoken", "accessexception"):
            raise UserError(EXPIRED)
        raise UserError("Moodle hat die Anfrage abgelehnt.")
    return data


def _with_token(fileurl: str, token: str) -> str:
    parts = urlsplit(fileurl.replace("/pluginfile.php", "/webservice/pluginfile.php", 1)
                     if "/webservice/pluginfile.php" not in fileurl else fileurl)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != "token"] + [("token", token)]
    return urlunsplit(parts._replace(query=urlencode(query)))


def file_key(fileurl: str) -> str:
    """Erkennungsmerkmal einer Moodle-Datei: Adresse ohne Abfrage (enthält Kontext, Bereich, Version, Name)."""
    parts = urlsplit(fileurl)
    return urlunsplit((parts.scheme, parts.netloc, parts.path.replace("/webservice/pluginfile.php", "/pluginfile.php", 1), "", ""))


def course_files(sections: list[dict]) -> list[dict]:
    """Alle sichtbaren Dateien eines Kurses: [{url, name, size}]."""
    out = []
    for section in sections:
        if not section.get("uservisible", True):
            continue
        for m in section.get("modules", []):
            if not m.get("uservisible", True) or m.get("modname") in NOT_MATERIALS:
                continue
            for f in m.get("contents") or []:
                if f.get("type") == "file" and f.get("fileurl") and f.get("filename"):
                    out.append({"url": f["fileurl"], "name": f["filename"], "size": f.get("filesize") or 0})
    return out


def _download(client: httpx.Client, url: str, fileurl: str, token: str, out) -> None:
    if urlsplit(fileurl)[:2] != urlsplit(url)[:2]:
        raise UserError("Datei liegt nicht auf deinem Moodle.")
    try:
        with client.stream("GET", _with_token(fileurl, token)) as r:
            if r.status_code != 200:
                raise UserError(EXPIRED if r.status_code in (401, 403) else f"Download fehlgeschlagen (Fehler {r.status_code}).")
            size = 0
            for chunk in r.iter_bytes():
                size += len(chunk)
                if size > MAX_BYTES:
                    raise UserError("Datei zu groß.")
                out.write(chunk)
    except httpx.HTTPError:
        raise UserError("Moodle ist nicht erreichbar. Ist der Laptop online?") from None
    if "json" in r.headers.get("content-type", "") and size < 10_000:
        # Moodle meldet Fehler als JSON, aber .json/.ipynb-Dateien sind auch JSON
        out.seek(0)
        if b'"errorcode"' in out.read():
            raise UserError(EXPIRED)
    out.seek(0)


def _connected(cfg: dict) -> tuple[str, str]:
    if not cfg["moodle_token"] or not cfg["moodle_url"]:
        raise UserError("Moodle ist noch nicht verbunden (Einstellungen → Verbindungen → Moodle).")
    return cfg["moodle_url"], cfg["moodle_token"]


# --- Anmelden ----------------------------------------------------------------


class StartIn(BaseModel):
    url: str = Field(min_length=3, max_length=300)


@router.post("/connections/moodle/start")
def start(body: StartIn, request: Request):
    url, passport = site_url(body.url), secrets.token_hex(8)
    request.app.state.moodle_login = (url, passport)  # nur im Speicher, nichts Geheimes
    return {"launch": launch_url(url, passport)}


class FinishIn(BaseModel):
    link: str = Field(min_length=10, max_length=4000)


@router.post("/connections/moodle/finish")
def finish(body: FinishIn, request: Request, s: Store = Depends(store)):
    pending = getattr(request.app.state, "moodle_login", None)
    if not pending:
        raise UserError("Bitte zuerst auf „Anmelden“ klicken.")
    url, passport = pending
    signature, token = decode_link(body.link)
    with _client() as client:
        info = call(client, url, token, "core_webservice_get_site_info")
    # Moodle signiert mit md5(Adresse + passport): so stammt der Link sicher aus genau dieser Anmeldung
    roots = {url, url + "/", str(info.get("siteurl", "")), str(info.get("siteurl", "")).rstrip("/") + "/"}
    if signature not in {hashlib.md5((r + passport).encode()).hexdigest() for r in roots}:
        raise UserError("Der Link gehört nicht zu dieser Anmeldung. Bitte noch einmal auf „Anmelden“ klicken.")
    request.app.state.moodle_login = None
    save(s.conn, {"moodle_url": url, "moodle_token": token, "moodle_site": str(info.get("sitename", ""))[:100]})
    return {"site": info.get("sitename", "")}


@router.delete("/connections/moodle")
def disconnect(s: Store = Depends(store)):
    """Token vergessen; Zuordnungen und schon geholte Dateien bleiben (neu verbunden holt Vivi nichts doppelt)."""
    save(s.conn, {"moodle_token": "", "moodle_site": ""})
    return {"ok": True}


# --- Kurse ↔ Module ----------------------------------------------------------


@router.get("/moodle/courses")
def courses(s: Store = Depends(store)):
    cfg = load(s.conn)
    url, token = _connected(cfg)
    with _client() as client:
        uid = call(client, url, token, "core_webservice_get_site_info")["userid"]
        found = call(client, url, token, "core_enrol_get_users_courses", userid=uid)
    modules = {r["id"] for r in s.conn.execute("SELECT id FROM folders WHERE parent_id IS NULL")}
    mapping = {k: v for k, v in cfg["moodle_courses"].items() if v in modules}  # gelöschte Module vergessen
    return [{"id": c["id"], "name": c.get("fullname") or c.get("shortname") or str(c["id"]),
             "module_id": mapping.get(str(c["id"]))} for c in found]


class MapIn(BaseModel):
    module_id: int | None = None
    new_name: str | None = Field(default=None, max_length=200)  # statt module_id: neues Modul mit diesem Namen


@router.put("/moodle/courses/{course_id}")
def map_course(course_id: int, body: MapIn, s: Store = Depends(store)):
    cfg = load(s.conn)
    module_id = body.module_id
    if body.new_name:
        name = clean_name(body.new_name.strip(), fix=True)
        row = s.conn.execute("SELECT id FROM folders WHERE parent_id IS NULL AND name = ?", (name,)).fetchone()
        module_id = row["id"] if row else s.create_folder(None, name)
    if module_id is not None:
        if s.folder(module_id)["parent_id"] is not None or module_id == s.inbox_id():
            raise UserError("Bitte ein Modul wählen.")
    mapping = {k: v for k, v in cfg["moodle_courses"].items() if k != str(course_id)}
    if module_id is not None:
        mapping[str(course_id)] = module_id
    save(s.conn, {"moodle_courses": mapping})
    return {"module_id": module_id}


# --- Neue Dateien holen ------------------------------------------------------


class SyncIn(BaseModel):
    module_id: int | None = None  # None = alle zugeordneten Kurse


@router.post("/moodle/sync")
def sync(body: SyncIn, request: Request, s: Store = Depends(store)):
    """Holt nur Dateien, die Vivi von Moodle noch nie geholt hat (auch gelöschte kommen nicht wieder).

    shortcut: läuft in der Anfrage, bei vielen neuen Dateien wartet die Oberfläche; bei Bedarf als Hintergrundauftrag.
    """
    cfg = load(s.conn)
    url, token = _connected(cfg)
    targets = {int(c): m for c, m in cfg["moodle_courses"].items() if body.module_id in (None, m)}
    if not targets:
        raise UserError("Diesem Modul ist noch kein Moodle-Kurs zugeordnet (Einstellungen → Verbindungen → Moodle).")
    result = {"neu": 0, "bekannt": 0, "zu_gross": 0, "fehler": 0}
    ok = False
    try:
        _fetch_new(s, url, token, targets, result)
        ok = True
    finally:
        request.app.state.track("moodle_synced", erfolg=ok, neu=result["neu"], fehler=result["fehler"])
        if result["neu"]:  # auch bei Abbruch mittendrin: Geholtes einlesen
            request.app.state.indexer.wake()
    return result


def _fetch_new(s: Store, url: str, token: str, targets: dict[int, int], result: dict) -> None:
    """Zählt in result mit, damit nach einem Abbruch feststeht, was schon da ist."""
    seen = {r["url"] for r in s.conn.execute("SELECT url FROM moodle_files")}
    with _client() as client:
        for course_id, module_id in targets.items():
            try:
                s.folder(module_id)
            except NotFound:
                continue
            for f in course_files(call(client, url, token, "core_course_get_contents", courseid=course_id)):
                key = file_key(f["url"])
                if key in seen:
                    result["bekannt"] += 1
                    continue
                if f["size"] > MAX_BYTES:
                    result["zu_gross"] += 1
                    continue
                with tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024) as tmp:
                    try:
                        _download(client, url, f["url"], token, tmp)
                    except UserError as e:
                        if str(e) == EXPIRED:
                            raise
                        result["fehler"] += 1
                        continue
                    folder = _folder_in(module_id, f["name"], s.tree())

                    def remember(file_id: int, key=key):
                        s.conn.execute("UPDATE files SET source_url = ? WHERE id = ?", (key, file_id))

                    try:
                        s.save_upload(folder, f["name"], tmp, on_create=remember)
                    except Conflict:
                        result["fehler"] += 1
                        continue
                with s.conn:
                    s.conn.execute("INSERT OR IGNORE INTO moodle_files (url) VALUES (?)", (key,))
                seen.add(key)
                result["neu"] += 1
