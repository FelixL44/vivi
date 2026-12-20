"""Starter im App-Bundle (nur Standardbibliothek; start.sh ruft ihn mit uvs eigenem Python 3.12 auf).

- Erster Start oder neuere DMG: kopiert die mitgelieferte Version (Resources/app) nach
  ~/Library/Application Support/Vivi/versions/<version>-<zufall>, baut dort mit uv die Python-Umgebung und lädt die
  Lesemodelle; den Fortschritt zeigt eine kleine Seite im Browser (FastAPI ist dann noch nicht installiert).
- Startet die aktive Version und wartet. Beendet sie sich mit Code 42, liegt ein vorbereitetes Update bereit
  (updates.py): Datenbank sichern, neue Version starten, erst nach ihrer Startbestätigung aktiv setzen, sonst
  Sicherung zurückspielen und die bisherige Version öffnen.
Im Bundle selbst wird nie etwas geschrieben, sonst bräche die Signatur.

Windows: derselbe Starter, aufgerufen von start.ps1 mit pythonw (ohne Konsole); Daten unter
%LOCALAPPDATA%\\Vivi, Kindprozesse ohne Konsolenfenster, Ausgaben ins Protokoll."""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import webbrowser
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WINDOWS = sys.platform == "win32"
SEED = Path(__file__).resolve().parent / "app"
DEFAULT_HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Vivi" if WINDOWS else Path.home() / "Library/Application Support/Vivi"
HOME = Path(os.environ.get("VIVI_HOME") or DEFAULT_HOME)
VERSIONS = HOME / "versions"
NAME = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+-[a-zA-Z0-9_]+")
UPDATE = 42  # Exit-Code der App: Update liegt bereit
READY_TIMEOUT = 180  # Sekunden, bis die neue Version ihr Fenster zeigen muss
LOG = HOME / "Vivi.log" if WINDOWS else Path.home() / "Library/Logs/Vivi.log"
if WINDOWS and sys.stdout is None:  # pythonw hat keine Konsole: alles ins Protokoll (start.sh leitet am Mac selbst um)
    HOME.mkdir(parents=True, exist_ok=True)
    sys.stdout = sys.stderr = open(LOG, "a", encoding="utf8", buffering=1)
# Windows: Kindprozesse (uv, Python) ohne eigenes Konsolenfenster, ihre Ausgabe ins Protokoll
QUIET = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}


def python_in(folder: Path) -> Path:
    return folder / "backend/.venv" / ("Scripts/python.exe" if WINDOWS else "bin/python")


def record(path: Path, value) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value), encoding="utf8")
    os.replace(tmp, path)


def read(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf8")) if path.exists() else default


def version(folder: Path) -> tuple[int, ...]:
    text = (folder / "backend/pyproject.toml").read_text(encoding="utf8")
    return tuple(map(int, tomllib.loads(text)["project"]["version"].split(".")))


def numbers(name: str) -> tuple[int, ...]:
    """„1.2.0-abc“ → (1, 2, 0)"""
    return tuple(map(int, name.split("-")[0].split(".")))


def folder_for(name: str) -> Path:
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("Ungültiger Versionsordner")
    return VERSIONS / name


def usable(name) -> bool:
    try:
        return python_in(folder_for(name)).exists()
    except ValueError:
        return False


def backup(source: Path, dest: Path) -> None:
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(dest)) as dst:
        src.backup(dst)


def app_command(folder: Path, *args: str) -> list[str]:
    # -c statt des Skripts in .venv/bin: dessen Shebang verträgt das Leerzeichen in „Application Support“ nicht sicher
    return [str(python_in(folder)), "-c", "from studirag.main import run; run()", *args]


def start(folder: Path, args: list[str], **extra: str) -> subprocess.Popen:
    env = dict(os.environ, VIVI_INSTALL_ROOT=str(HOME), **extra)
    out = {"stdout": sys.stdout, "stderr": subprocess.STDOUT} if WINDOWS else {}  # Mac: start.sh leitet schon ins Protokoll
    return subprocess.Popen(app_command(folder, *args), cwd=folder / "backend", env=env, **QUIET, **out)


# --- Einrichtung mit Fortschrittsseite --------------------------------------------------------------------------

PAGE = """<!doctype html><html lang="de"><meta charset="utf-8"><title>Vivi. wird eingerichtet</title>
<meta name="viewport" content="width=device-width">
<style>
body{font:16px/1.5 "Helvetica Neue",Arial,sans-serif;background:#eaeaea;color:#1e1e1e;margin:0;display:grid;place-items:center;min-height:100vh}
main{background:#f7f7f7;border-radius:4px;box-shadow:0 0 0 1px #d4d4d4;padding:40px;max-width:520px;width:calc(100% - 48px)}
h1{font-weight:300;font-size:32px;letter-spacing:-.04em;margin:0 0 8px}h1 b{color:#7845CC;font-weight:600}h1 i{color:#00F5D4;font-style:normal;font-weight:600}
img{height:96px;image-rendering:pixelated;display:block;margin-bottom:16px}
ol{padding-left:20px}li{margin:6px 0;color:#777}li.now{color:#1e1e1e;font-weight:600}li.done{color:#1e1e1e}li.done::marker{content:"✓  "}
.detail{font:12px ui-monospace,monospace;color:#555;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-height:1.5em}
.small{font:12px ui-monospace,monospace;text-transform:uppercase;letter-spacing:.08em;color:#555}.error{color:#b00020}
</style><main>
<img src="/vivi.gif" alt="">
<h1><b>Vivi</b><i>.</i> richtet sich ein</h1>
<p id="intro">Das passiert nur beim ersten Start und dauert je nach Internet 5–15 Minuten. Du kannst so lange etwas anderes machen.</p>
<ol id="steps"></ol><p class="detail" id="detail"></p><p class="small" id="time"></p><p id="end"></p></main>
<script>
const steps=["Programmbibliotheken installieren","Lesemodelle für PDFs, Bilder und Aufnahmen laden (ca. 2 GB)","Vivi öffnen"];
const t0=Date.now();
async function poll(){
  let s; try{s=await (await fetch("/status",{cache:"no-store"})).json()}catch(e){return}
  document.getElementById("steps").innerHTML=steps.map((x,i)=>`<li class="${i+1<s.schritt||s.fertig?"done":i+1==s.schritt?"now":""}">${x}</li>`).join("");
  document.getElementById("detail").textContent=s.fehler?"":s.detail;
  const m=Math.floor((Date.now()-t0)/60000);document.getElementById("time").textContent=s.fehler||s.fertig?"":`läuft seit ${m} min`;
  const end=document.getElementById("end");
  if(s.fehler){end.className="error";end.textContent=s.fehler;return}
  if(s.fertig){end.textContent="Fertig! Vivi öffnet sich jetzt im eigenen Fenster. Diesen Tab kannst du schließen.";return}
  setTimeout(poll,1000)
}
poll()
</script></html>"""


class Progress:
    """Zustand der Einrichtung für die Seite; der Server lauscht nur auf 127.0.0.1 und liefert nur diesen Zustand."""

    def __init__(self, gif: Path | None):
        self.state = {"schritt": 0, "detail": "", "fehler": None, "fertig": False}
        progress, picture = self, gif.read_bytes() if gif and gif.exists() else b""

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":  # gegen DNS-Rebinding
                    return self.send_error(403)
                body, kind = {"/": (PAGE.encode(), "text/html; charset=utf-8"), "/vivi.gif": (picture, "image/gif"),
                              "/status": (json.dumps(progress.state).encode(), "application/json")}.get(self.path, (None, None))
                if body is None:
                    return self.send_error(404)
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/"

    def run(self, cmd: list[str], **kw) -> None:
        """Befehl ausführen, Ausgabe ins Log und die letzte Zeile auf die Seite (auch Fortschrittsbalken mit \\r)."""
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw, **QUIET)
        rest = b""
        while chunk := proc.stdout.read1(4096):
            sys.stdout.buffer.write(chunk)
            *lines, rest = re.split(rb"[\r\n]", rest + chunk)
            for line in filter(bytes.strip, lines):
                self.state["detail"] = line.decode("utf8", "replace").strip()[-140:]
        sys.stdout.flush()
        if proc.wait():
            raise subprocess.CalledProcessError(proc.returncode, cmd[:2])


def install_seed(progress: Progress) -> str:
    """Mitgelieferte Version einrichten; gibt den Namen des fertigen Versionsordners zurück."""
    target = Path(tempfile.mkdtemp(prefix=".".join(map(str, version(SEED))) + "-", dir=VERSIONS))
    try:
        shutil.copytree(SEED, target, dirs_exist_ok=True)
        progress.state["schritt"] = 1
        env = dict(os.environ, UV_PROJECT_ENVIRONMENT=str(target / "backend/.venv"))
        progress.run([os.environ["VIVI_UV"], "sync", "--frozen", "--no-dev", "--python", sys.executable],
                     cwd=target / "backend", env=env)
        progress.state["schritt"] = 2
        progress.run(app_command(target, "--setup"), cwd=target / "backend")
        progress.state["schritt"] = 3
        return target.name
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise


def setup() -> str:
    progress = Progress(SEED / "frontend/dist/vivi/think.gif")
    webbrowser.open(progress.url)
    try:
        name = install_seed(progress)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"Einrichtung fehlgeschlagen: {exc!r}", flush=True)
        progress.state["fehler"] = ("Das hat leider nicht geklappt. Ist das Internet verbunden? Dann öffne Vivi bitte "
                                    f"einfach noch einmal. Falls es wieder passiert: Das Protokoll liegt unter {LOG}.")
        time.sleep(30)  # Seite fragt jede Sekunde nach: so sieht sie die Meldung noch
        raise SystemExit(1)
    progress.state["fertig"] = True
    return name


# --- Start und Wechsel ------------------------------------------------------------------------------------------

def launch(args: list[str]) -> int:
    active_file, journal = HOME / "active.json", HOME / "transition.json"
    ready, request = HOME / "ready", HOME / "request"
    db = Path(os.environ.get("STUDIRAG_DATA") or Path.home() / "StudiRAG").resolve() / ".studirag/studirag.db"
    saved = db.with_name("before-vivi-update.db")

    def finish(change: dict) -> None:
        """Wechsel abschließen: aktiv setzen und Altes aufräumen, oder Sicherung zurück und neuen Ordner löschen."""
        if ready.exists():
            record(active_file, change["next"])
            # Älteres aufräumen; die vorige Version bleibt als Rückweg, Neueres könnte gerade vorbereitet werden
            for old in VERSIONS.iterdir():
                if (old.is_dir() and NAME.fullmatch(old.name) and old.name != change["previous"]
                        and numbers(old.name) < numbers(change["next"])):
                    shutil.rmtree(old, ignore_errors=True)
        else:
            if change["backup"]:
                backup(Path(change["backup"]), Path(change["db"]))
            shutil.rmtree(folder_for(change["next"]), ignore_errors=True)
            print("Update zurückgenommen, die bisherige Version wird geöffnet.", flush=True)
        if change["backup"]:
            Path(change["backup"]).unlink(missing_ok=True)
        saved.unlink(missing_ok=True)
        journal.unlink()
        ready.unlink(missing_ok=True)

    def switch(name: str) -> subprocess.Popen:
        """Neue Version auf Probe starten; startet sie nicht, läuft die bisherige weiter."""
        change = {"db": str(db), "backup": None, "next": name, "previous": read(active_file)}
        child = None
        try:
            if db.exists():
                backup(db, saved)
                change["backup"] = str(saved)
            ready.unlink(missing_ok=True)
            record(journal, change)
            child = start(folder_for(name), args, VIVI_UPDATE_READY=str(ready), VIVI_UPDATE_REQUEST=str(request))
            deadline = time.monotonic() + READY_TIMEOUT
            while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.2)
            if not ready.exists() and child.poll() is None:
                child.kill()
                child.wait()
        except (OSError, ValueError, sqlite3.Error) as exc:
            print(f"Neue Version konnte nicht starten: {exc!r}", flush=True)
        succeeded = ready.exists()
        if journal.exists():
            finish(change)
        if succeeded:
            return child
        return start(folder_for(read(active_file)), args, VIVI_UPDATE_REQUEST=str(request), VIVI_UPDATE_FAILED="1")

    if journal.exists():  # letzter Wechsel unterbrochen (Rechner aus): sauber abschließen
        finish(read(journal))
    request.unlink(missing_ok=True)
    active = read(active_file)
    pending = None
    if not usable(active) or version(SEED) > version(folder_for(active)):
        pending = setup()
        if not usable(active):  # erste Einrichtung: es gibt nichts, wohin man zurückkönnte
            record(active_file, pending)
            pending = None
    child = switch(pending) if pending else start(folder_for(read(active_file)), args, VIVI_UPDATE_REQUEST=str(request))
    while child.wait() == UPDATE and request.exists():
        name = request.read_text(encoding="utf8").strip()
        request.unlink()
        child = switch(name)
    return child.returncode


def main(args: list[str]) -> int:
    VERSIONS.mkdir(parents=True, exist_ok=True)
    lock = open(HOME / "launcher.lock", "w")
    try:
        if WINDOWS:
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:  # Vivi läuft schon (BlockingIOError bzw. PermissionError unter Windows): nur ein Fenster öffnen (main.run findet die laufende Instanz)
        active = read(HOME / "active.json")
        return start(folder_for(active), [*args, "--reopen"]).wait() if usable(active) else 0
    return launch(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
