"""Signierte Updates für die Mac-App (DMG). Ins Netz geht nur der Abruf von latest.json und dem Paket auf
felixlick.me, ohne Kennung, Cookies, Proxies oder Weiterleitungen.

Ablauf: latest.json = {payload, signature}, payload = {version, notes, sha256} mit Ed25519 signiert (der private
Schlüssel liegt nur auf dem Release-Mac, macos/sign_release.py). Installieren lädt Vivi-<version>.zip, prüft die
Prüfsumme, entpackt nur backend/ und frontend/dist/ in einen neuen Versionsordner unter
~/Library/Application Support/Vivi/versions/, baut dort die Python-Umgebung und beendet die App mit Code 42.
Der Starter (macos/launcher.py) wechselt dann und nimmt alles zurück, wenn die neue Version nicht startet."""
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import zipfile
from io import BytesIO
from pathlib import Path

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from fastapi import APIRouter, BackgroundTasks, Depends, Request

from . import settings
from .api import store
from .storage import Conflict, Store, UserError

router = APIRouter(prefix="/api/updates")
ORIGIN = os.environ.get("VIVI_UPDATE_URL", "https://felixlick.me/vivi/updates/")  # anders nur für den Ende-zu-Ende-Test
ROOT = Path(__file__).resolve().parents[2]  # Versionsordner mit backend/ und frontend/
PUBLIC_KEY = Path(__file__).with_name("update-key.pem")
VERSION = re.compile(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})")
MAX_ZIP = 128 << 20
DAY = 86400
operation = threading.Lock()


def version(root: Path) -> str:
    return tomllib.loads((root / "backend/pyproject.toml").read_text(encoding="utf8"))["project"]["version"]


def managed() -> bool:
    """Nur die Mac-App (Starter mit Versionsordnern) kann Updates einspielen; ZIP- und Entwicklerstarts nicht."""
    return bool(os.environ.get("VIVI_INSTALL_ROOT") and os.environ.get("VIVI_UPDATE_REQUEST"))


def verify(envelope: dict) -> dict:
    payload = base64.b64decode(envelope["payload"], validate=True)
    signature = base64.b64decode(envelope["signature"], validate=True)
    load_pem_public_key(PUBLIC_KEY.read_bytes()).verify(signature, payload)
    info = json.loads(payload)
    if not VERSION.fullmatch(info["version"]) or not re.fullmatch("[0-9a-f]{64}", info["sha256"]):
        raise ValueError("Version oder Prüfsumme ungültig")
    if not isinstance(info["notes"], str) or not 1 <= len(info["notes"]) <= 2000:
        raise ValueError("Beschreibung ungültig")
    return info


def newer(info: dict) -> bool:
    return tuple(map(int, info["version"].split("."))) > tuple(map(int, version(ROOT).split(".")))


def download(filename: str, sink, limit: int) -> None:
    with httpx.stream("GET", ORIGIN + filename, trust_env=False, follow_redirects=False, timeout=30) as response:
        response.raise_for_status()
        for part in response.iter_bytes(65536):
            if sink.tell() + len(part) > limit:
                raise ValueError("Download zu groß")
            sink.write(part)


@router.post("/check")
def check(automatic: bool = False, s: Store = Depends(store)):
    """automatic: beim Öffnen, nur mit ihrer Zustimmung und höchstens einmal am Tag im Netz (sonst gespeichertes Ergebnis)."""
    with operation:
        cfg = settings.load(s.conn)
        result = {"current": version(ROOT), "available": None, "managed": managed()}
        if automatic and (not cfg["auto_updates"] or not result["managed"]):
            return result
        try:
            if automatic and time.time() - cfg["update_checked"] < DAY:
                envelope = cfg["update_manifest"]
                if not envelope:
                    return result
            else:
                settings.save(s.conn, {"update_checked": time.time()})
                buf = BytesIO()
                download("latest.json", buf, 16384)
                envelope = json.loads(buf.getvalue())
                verify(envelope)
                settings.save(s.conn, {"update_manifest": envelope})
            info = verify(envelope)
            if newer(info):
                result["available"] = {"version": info["version"], "notes": info["notes"]}
        except (ValueError, KeyError, TypeError, OSError, InvalidSignature, httpx.HTTPError) as exc:
            if not automatic:
                raise UserError("Die Suche nach Updates hat nicht geklappt. Ist das Internet verbunden? Bitte später noch einmal versuchen.") from exc
        return result


def extract(archive: zipfile.ZipFile, target: Path) -> None:
    """Nur Vivi/backend/… und Vivi/frontend/dist/…; Pfadtricks (.., absolute Pfade, Laufwerke) brechen ab."""
    if sum(item.file_size for item in archive.infolist()) > MAX_ZIP * 4:
        raise ValueError("Paket zu groß")
    for item in archive.infolist():
        parts = item.filename.split("/")
        if item.is_dir() or not (parts[:2] == ["Vivi", "backend"] or parts[:3] == ["Vivi", "frontend", "dist"]):
            continue
        if any(not p or p in (".", "..") or "\\" in p or ":" in p for p in parts):
            raise ValueError("Ungültiger Dateiname im Paket")
        output = (target / Path(*parts[1:])).resolve()
        if not output.is_relative_to(target):
            raise ValueError("Ungültiger Paketpfad")
        output.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(item) as source, output.open("xb") as dest:
            shutil.copyfileobj(source, dest)


def prepare(home: Path, info: dict) -> Path:
    """Neuer Versionsordner mit fertiger Python-Umgebung; bei jedem Fehler wieder weg."""
    versions = home / "versions"
    versions.mkdir(parents=True, exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix=info["version"] + "-", dir=versions)).resolve()
    try:
        with tempfile.TemporaryFile(dir=versions) as tmp:
            download(f"Vivi-{info['version']}.zip", tmp, MAX_ZIP)
            tmp.seek(0)
            if hashlib.file_digest(tmp, "sha256").hexdigest() != info["sha256"]:
                raise ValueError("Prüfsumme ungültig")
            with zipfile.ZipFile(tmp, metadata_encoding="utf-8") as archive:
                extract(archive, target)
        if version(target) != info["version"] or not (target / "frontend/dist/index.html").is_file():
            raise ValueError("Unvollständiges Update")
        env = dict(os.environ, UV_PROJECT_ENVIRONMENT=str(target / "backend/.venv"))
        subprocess.run([os.environ["VIVI_UV"], "sync", "--frozen", "--no-dev", "--python", sys._base_executable],
                       cwd=target / "backend", env=env, check=True, timeout=1800,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # Windows: kein Konsolenfenster
        return target
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise


@router.post("/install/{wanted}")
def install(wanted: str, request: Request, background: BackgroundTasks, s: Store = Depends(store)):
    if not managed() or not os.environ.get("VIVI_UV") or not hasattr(request.app.state, "restart_update"):
        raise UserError("Updates gibt es nur in der Mac-App von Vivi.")
    if not operation.acquire(blocking=False):
        raise Conflict("Vivi sucht oder lädt gerade schon ein Update.")
    try:
        if request.app.state.update_target:
            raise Conflict("Vivi startet bereits neu.")
        info = verify(settings.load(s.conn)["update_manifest"])
        if info["version"] != wanted or not newer(info):
            raise Conflict("Bitte noch einmal nach Updates suchen.")

        def busy():
            return request.app.state.pull["running"] or s.conn.execute(
                "SELECT 1 FROM jobs WHERE status IN ('waiting', 'running') LIMIT 1").fetchone()

        if busy():
            raise Conflict("Bitte warte, bis der laufende Auftrag fertig ist.")
        target = prepare(Path(os.environ["VIVI_INSTALL_ROOT"]), info)
        if busy():
            shutil.rmtree(target)
            raise Conflict("Bitte warte, bis der laufende Auftrag fertig ist.")
        request.app.state.update_target = target
        background.add_task(request.app.state.restart_update)
        return {"restarting": True}
    except (ValueError, KeyError, TypeError, InvalidSignature, OSError, httpx.HTTPError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        request.app.state.track("update_installed", erfolg=False)
        raise UserError("Das Update konnte nicht vorbereitet werden. Deine bisherige Version bleibt, wie sie ist.") from exc
    finally:
        operation.release()
