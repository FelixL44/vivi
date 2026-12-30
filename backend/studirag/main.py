import argparse
import hmac
import os
import socket
import sys
import threading
import time
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import cards, chat, feedback, glossary, jobs, memory, moodle, notebooks, onboarding, quiz, settings, summaries, undo, youtube
from . import session, updates
from .api import router
from .db import connect, migrate
from .indexing import Indexer, setup_models
from .providers import ProviderError, ollama_embed
from .search import Index
from .storage import INBOX, Store, UserError
from .telemetry import Sender, Tracker, close_open_sessions, error_code, system_info

HOST, PORT = "127.0.0.1", int(os.environ.get("STUDIRAG_PORT", 8765))
LAUNCH_TTL = 120  # Sekunden, bis das Fenster/der Browser den Einmal-Code der Start-URL eingelöst haben muss
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
APP_CSP = (
    "default-src 'self'; script-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' blob: data:; font-src 'self' data:; media-src 'self' blob:; worker-src 'self' blob:; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'self'"
)
PDFJS_CSP = APP_CSP.replace("script-src 'self'", "script-src 'self' 'wasm-unsafe-eval'").replace(
    "connect-src 'self'", "connect-src 'self' blob: data:"
)


def create_app(data_dir: Path | None = None, embed=None, executor=None, start_worker: bool = True,
               port: int | None = None) -> FastAPI:
    """embed/executor/start_worker gibt es für Tests (Fake-Embeddings, Docling im selben Prozess)."""
    data_dir = Path(data_dir or os.environ.get("STUDIRAG_DATA") or Path.home() / "StudiRAG")
    bound_port = PORT if port is None else port
    # Kein Netz zur Laufzeit: Modelle kommen aus dem lokalen Cache (geladen per --setup)
    for var in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        os.environ.setdefault(var, "1")
    internal = data_dir / ".studirag"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.job_stop.clear()
        app.state.answers = {}  # letzte Antwort je Chat: Chat-ID → providers.Abort, für „Stopp“
        default_dir = Path.home() / "StudiRAG"
        if os.name == "posix" and data_dir == default_dir:
            # Nur den Vivi-eigenen Ordner ändern, nie einen frei gewählten Elternordner.
            data_dir.mkdir(mode=0o700, exist_ok=True)
            fd = os.open(data_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fchmod(fd, 0o700)
            finally:
                os.close(fd)
        internal.mkdir(parents=True, exist_ok=True)
        app.state.index = Index(internal / "index")
        conn = connect(app.state.db_path)
        try:
            migrate(conn)
            jobs.recover(conn)
            Store(conn, app.state.modules_dir).reconcile()
            app.state.index.purge(conn)
            close_open_sessions(conn)
            s = settings.load(conn)
            settings.save(conn, {"sessions": s["sessions"] + 1, "first_start": s["first_start"] or time.time()})
            counts = conn.execute(
                """SELECT (SELECT COUNT(*) FROM folders WHERE parent_id IS NULL AND name != ?),
                          (SELECT COUNT(*) FROM files), (SELECT COUNT(*) FROM cards WHERE status = 'active')""",
                (INBOX,),
            ).fetchone()
        finally:
            conn.close()
        app.state.track(
            "app_start", **system_info(), chat_modell=s["chat_model"], lern_modell=s["cards_model"],
            such_modell=s["embed_model"], anbieter=s["provider"], schnellmodus=s["fast_mode"],
            sitzung_nr=s["sessions"] + 1, module=counts[0], dateien=counts[1], karten=counts[2],
        )  # fmt: skip
        if os.environ.get("VIVI_UPDATE_FAILED"):  # Starter hat auf die alte Version zurückgewechselt
            app.state.track("update_installed", erfolg=False)
        indexer = Indexer(
            app.state.db_path, app.state.modules_dir, app.state.cache_dir, app.state.index, app.state.embed, executor,
            app.state.track,
        )  # fmt: skip
        app.state.indexer = indexer
        app.state.sender = Sender(app.state.db_path)
        if start_worker:
            indexer.start()
            threading.Thread(target=onboarding.auto_pull, args=(app,), daemon=True).start()  # fehlende Modelle laden
            threading.Thread(target=settings.report_services, args=(app,), daemon=True).start()
            threading.Thread(target=feedback.send_waiting, args=(app,), daemon=True).start()
            app.state.sender.start()  # sendet nur mit Zustimmung
        session_path = session.session_file(data_dir, bound_port)
        session.publish(session_path, app.state.session_token)
        yield
        # Ein alter Token darf nach dem Beenden nichts mehr beweisen: wer ihn einmal abgefangen hat, könnte sich
        # sonst beim nächsten Start als Vivi ausgeben. Nur löschen, was noch von dieser Instanz stammt.
        try:
            if session_path.read_text() == app.state.session_token:
                session_path.unlink()
        except OSError:
            pass
        jobs.stop(app)
        memory.stop(app)
        indexer.stop()
        app.state.sender.stop()
        app.state.track.end_session()

    app = FastAPI(title="Vivi.", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.update_target = None  # vorbereiteter Versionsordner (updates.install); beim Beenden an den Starter
    app.state.session_token = session.new_secret()
    scope = session.new_secret()
    browser_cookie = session.new_secret()
    # Einmal-Codes für die Start-URL statt des Tokens: landet die URL irgendwo (Verlauf, Logs), ist der Code schon verbraucht
    launch_codes: dict[str, float] = {}

    def issue_launch() -> str:
        code = session.new_secret()
        launch_codes[code] = time.monotonic() + LAUNCH_TTL
        return code

    def take_launch(code: str) -> bool:
        now = time.monotonic()
        for known, expires in list(launch_codes.items()):
            if expires < now:
                launch_codes.pop(known, None)
            elif hmac.compare_digest(code.encode(), known.encode()):
                launch_codes.pop(known, None)
                return True
        return False

    app.state.issue_launch = issue_launch
    app.state.modules_dir = data_dir / "Module"
    app.state.db_path = internal / "studirag.db"
    app.state.cache_dir = internal / "cache"  # Docling-Ergebnisse je Datei-Hash
    app.state.pull = {"running": False, "model": None, "completed": 0, "total": 0, "error": None}  # Modelle laden
    app.state.job_stop = threading.Event()
    app.state.deleted = {}  # zuletzt Gelöschtes für „Rückgängig“ (undo.py)
    app.state.memory_timers = {}  # chat_id → Timer: Erinnerungen später prüfen (memory.schedule)
    app.state.memory_background = start_worker  # Tests rufen memory.run_extraction selbst auf
    app.state.track = Tracker(app.state.db_path)  # anonyme Nutzungsdaten, siehe telemetry.py

    def embed_with_settings(texts: list[str]) -> list[list[float]]:
        conn = connect(app.state.db_path)  # Einstellungen bei jedem Aufruf frisch: Wechsel greift sofort
        try:
            s = settings.load(conn)
        finally:
            conn.close()
        return ollama_embed(texts, s["ollama_url"].rstrip("/"), s["embed_model"])

    app.state.embed = embed or embed_with_settings

    @app.exception_handler(UserError)
    async def user_error(request: Request, exc: UserError):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.exception_handler(ProviderError)
    async def provider_error(request: Request, exc: ProviderError):
        place = {"quiz": "abfrage", "cards": "karten", "glossary": "glossar", "settings": "einstellungen"}
        app.state.track("error", code=error_code(exc), ort=place.get(request.url.path.split("/")[2], "sonst"))
        return JSONResponse({"detail": str(exc)}, status_code=503)

    @app.middleware("http")
    async def require_app_header(request: Request, call_next):
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "Anfrage abgelehnt."}, status_code=403)
        path = request.url.path
        supplied = request.headers.get("x-felix-token", "")
        authenticated = hmac.compare_digest(supplied.encode(), app.state.session_token.encode())
        if path == "/api/session" and request.method == "POST" and (
            authenticated or take_launch(request.headers.get("x-felix-launch", ""))
        ):
            response = JSONResponse({"scope": scope}, headers={"Cache-Control": "no-store"})
            response.set_cookie("felix", browser_cookie, path=f"/api/{scope}/", httponly=True, samesite="strict")
            return response
        if path.startswith(f"/api/{scope}/"):
            cookie = request.cookies.get("felix", "")
            if not hmac.compare_digest(cookie.encode(), browser_cookie.encode()):
                return JSONResponse({"detail": "Vivi bitte erneut öffnen."}, status_code=401)
            request.scope["path"] = "/api/" + path[len(f"/api/{scope}/"):]
            request.scope["raw_path"] = request.scope["path"].encode()
        elif (path == "/api" or path.startswith("/api/")) and not authenticated:
            return JSONResponse({"detail": "Vivi bitte über den Starter öffnen."}, status_code=401)
        # Fremde Webseiten können per Formular an 127.0.0.1 posten, aber keine eigenen Header setzen (CSRF)
        if request.method not in ("GET", "HEAD") and request.headers.get("x-studirag") != "1":
            return JSONResponse({"detail": "Anfrage abgelehnt."}, status_code=403)
        response = await call_next(request)
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers.setdefault("Cache-Control", "no-store")
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers.setdefault("Content-Security-Policy", PDFJS_CSP if path.startswith("/pdfjs/") else APP_CSP)
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        return response

    # Nur unser eigener Hostname: verhindert DNS-Rebinding von fremden Webseiten
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.get("/session-proof/{challenge}", include_in_schema=False)
    def session_proof(challenge: str):
        return session.proof(app.state.session_token, challenge)

    @app.post("/api/launch", include_in_schema=False)
    def launch():
        """Neuer Einmal-Code für einen zweiten Start; die Middleware verlangt dafür das Sitzungs-Token."""
        return {"code": issue_launch()}

    app.include_router(updates.router)
    app.include_router(router)
    app.include_router(settings.router)
    app.include_router(chat.router)
    app.include_router(cards.router)
    app.include_router(glossary.router)
    app.include_router(jobs.router)
    app.include_router(summaries.router)
    app.include_router(notebooks.router)
    app.include_router(youtube.router)
    app.include_router(moodle.router)
    app.include_router(quiz.router)
    app.include_router(memory.router)
    app.include_router(undo.router)
    app.include_router(feedback.router)
    app.include_router(onboarding.router)
    if FRONTEND_DIST.exists():
        app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
    return app


def _bind_port(window: bool) -> int:
    """Fester Port nur mit STUDIRAG_PORT oder im privaten App-Fenster; im Browsermodus je Start ein frischer Zufallsport."""
    if raw := os.environ.get("STUDIRAG_PORT"):
        return int(raw)
    return PORT if window else 0


def _bind_listener(host: str, port: int) -> socket.socket:
    """Bindet den lokalen Server-Socket; unter Windows exklusiv (ohne SO_REUSEADDR), damit kein zweites Konto mitlauscht."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "nt":
            sock.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", -5), 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.set_inheritable(False)
        return sock
    except OSError:
        sock.close()
        raise


def run() -> None:
    parser = argparse.ArgumentParser(prog="studirag")
    parser.add_argument("--window", action="store_true", help="im eigenen App-Fenster statt im Browser öffnen")
    parser.add_argument("--no-open", action="store_true", help="weder Browser noch Fenster öffnen")
    parser.add_argument("--setup", action="store_true", help="einmalig Modelle herunterladen (braucht Internet)")
    parser.add_argument("--reopen", action="store_true", help=argparse.SUPPRESS)  # Starter: nur ein Fenster der laufenden Vivi
    args = parser.parse_args()
    if args.setup:
        setup_models()
        return

    explicit_port = int(raw) if (raw := os.environ.get("STUDIRAG_PORT")) else None
    found = _launch_code(explicit_port)
    if found:  # zweiter Doppelklick: nur Fenster bzw. Browser öffnen
        url, code = found
        url += "#felix=" + code
        if args.window:
            _open_window(url)
        elif not args.no_open:
            webbrowser.open(url)
        return
    if args.reopen:  # keine Vivi gefunden (z. B. gerade beendet): nichts tun statt eine zweite zu starten
        return

    wanted_port = _bind_port(args.window)
    try:
        listener = _bind_listener(HOST, wanted_port)
    except OSError:
        raise SystemExit(f"Vivi konnte nicht starten: Ein anderes Programm benutzt Port {wanted_port}.") from None
    actual_port = listener.getsockname()[1]
    url = f"http://{HOST}:{actual_port}"
    app = create_app(port=actual_port)
    url += "#felix=" + app.state.issue_launch()
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=actual_port, access_log=False))

    def restart_update():
        """Update vorbereitet: Fenster schließen, Server beenden; danach meldet run() dem Starter den Ordner."""
        if args.window:
            import webview
            for window in list(webview.windows):
                window.destroy()
        server.should_exit = True

    app.state.restart_update = restart_update
    # Warten über ein Event statt thread.join(): ein von Ctrl+C unterbrochenes join() markiert in Python 3.12
    # den noch laufenden Thread als beendet, dann stürbe der Server ohne Herunterfahren
    stopped = threading.Event()

    def serve():
        try:
            server.run(sockets=[listener])
        finally:
            listener.close()
            stopped.set()

    threading.Thread(target=serve, daemon=True).start()
    while not server.started and not stopped.is_set():
        time.sleep(0.05)
    if not server.started:
        raise SystemExit(f"Vivi konnte nicht starten: Ein anderes Programm benutzt Port {actual_port}.")
    if not args.window:
        print(f"Vivi läuft auf http://{HOST}:{actual_port}", flush=True)
        _report_ready(app)
    try:
        if args.window:
            _open_window(url, lambda: _report_ready(app))  # blockiert, bis das Fenster geschlossen wird
        else:
            if not args.no_open:
                webbrowser.open(url)
            while not stopped.wait(0.5):
                pass
    except KeyboardInterrupt:
        pass
    # Sauber herunterfahren: beendet auch einen laufenden Docling-Kindprozess (sonst bliebe die App unsichtbar aktiv)
    server.should_exit = True
    if app.state.update_target:  # Starter (macos/launcher.py) wechselt zur neuen Version
        stopped.wait()
        Path(os.environ["VIVI_UPDATE_REQUEST"]).write_text(app.state.update_target.name, encoding="utf8")
        raise SystemExit(42)
    stopped.wait(15)


def _launch_code(port: int | None) -> tuple[str, str] | None:
    """(Basis-URL, Einmal-Code) einer schon laufenden, per Beweis echten Vivi-Instanz; None = keine läuft."""
    found = session.running_instance(Path(os.environ.get("STUDIRAG_DATA") or Path.home() / "StudiRAG"), port, HOST)
    if not found:
        return None
    url, token = found
    try:
        headers = {"X-Felix-Token": token, "X-Studirag": "1"}
        code = httpx.post(f"{url}/api/launch", headers=headers, timeout=1, trust_env=False, follow_redirects=False).json()["code"]
        return (url, code) if isinstance(code, str) else None
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None


def _allowed_window_url(target_url: str, origin: str) -> bool:
    """Im App-Fenster ohne Adresszeile darf nur Vivi selbst geladen werden; fremde Links öffnen den Standardbrowser."""
    if target_url in ("about:blank", "about:srcdoc"):
        return True
    if target_url.startswith("blob:"):
        return _allowed_window_url(target_url[5:], origin)
    return urlsplit(target_url)[:2] == urlsplit(origin)[:2]


def _external_url_ok(target_url: str) -> bool:
    return urlsplit(target_url).scheme in ("http", "https", "mailto")


_WINDOW_GUARDED = False


def _restrict_window_navigation(origin: str) -> None:
    global _WINDOW_GUARDED
    if _WINDOW_GUARDED:
        return
    if sys.platform == "darwin":
        import objc
        import WebKit
        from webview.platforms import cocoa

        cls = cocoa.BrowserView.BrowserDelegate
        orig_decide = cls.webView_decidePolicyForNavigationAction_decisionHandler_
        raw_decide = orig_decide.callable
        link_clicked = getattr(WebKit, "WKNavigationTypeLinkActivated", 0)
        cancel = getattr(WebKit, "WKNavigationActionPolicyCancel", 0)

        def decide(self, wv, action, handler):
            target = str(action.request().URL() or "")
            if not _allowed_window_url(target, origin):
                if action.navigationType() == link_clicked and _external_url_ok(target):
                    webbrowser.open(target, 2, True)
                handler(cancel)
                return
            return raw_decide(self, wv, action, handler)

        objc.classAddMethod(cls, orig_decide.selector, objc.selector(decide, selector=orig_decide.selector, signature=orig_decide.signature))

        orig_create = cls.webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_
        raw_create = orig_create.callable

        def create(self, wv, config, action, features):
            target = str(action.request().URL() or "")
            if not _allowed_window_url(target, origin):
                # auch window.open aus einem Skript (Moodle-Anmeldung, Internet-Quellen): pywebview selbst öffnet nur Klicks
                if _external_url_ok(target):
                    webbrowser.open(target, 2, True)
                return None
            return raw_create(self, wv, config, action, features)

        objc.classAddMethod(cls, orig_create.selector, objc.selector(create, selector=orig_create.selector, signature=orig_create.signature))
        _WINDOW_GUARDED = True
    elif sys.platform == "win32":
        from webview.platforms import edgechromium

        raw_start = edgechromium.EdgeChrome.on_navigation_start

        def on_navigation_start(self, sender, args):
            target = str(args.Uri)
            if not _allowed_window_url(target, origin):
                args.Cancel = True
                if _external_url_ok(target):
                    webbrowser.open(target, 2, True)
                return
            return raw_start(self, sender, args)

        edgechromium.EdgeChrome.on_navigation_start = on_navigation_start
        _WINDOW_GUARDED = True


def _report_ready(app: FastAPI) -> None:
    """Nach einem Update: dem Starter melden, dass die neue Version läuft (nur einmal, auch wenn das Fenster neu lädt)."""
    if ready := os.environ.pop("VIVI_UPDATE_READY", None):
        Path(ready).touch()
        app.state.track("update_installed", erfolg=True)


def _open_window(url: str, on_loaded=lambda: None) -> None:
    import webview

    parts = urlsplit(url)
    _restrict_window_navigation(f"{parts.scheme}://{parts.netloc}")
    if sys.platform == "darwin":  # Name in der Menüleiste „Vivi.“ statt „Python“
        try:
            from Foundation import NSBundle

            bundle = NSBundle.mainBundle()
            (bundle.localizedInfoDictionary() or bundle.infoDictionary())["CFBundleName"] = "Vivi."
            if os.environ.get("VIVI_MIC"):  # nur unter dem Starter der Mac-App (stub.c), sonst beendet macOS den Prozess
                # WebKit prüft den Text im laufenden Prozess (Python), nicht in Vivis Info.plist, und lehnt ohne ihn ab
                bundle.infoDictionary()["NSMicrophoneUsageDescription"] = "Damit du Fragen an Vivi einsprechen kannst."
        except Exception:
            pass
    webview.settings["ALLOW_DOWNLOADS"] = True
    window = webview.create_window("Vivi.", url, width=1280, height=840, min_size=(900, 600))
    window.events.loaded += on_loaded  # erst jetzt ist die neue Version wirklich sichtbar
    # Windows (WinForms) braucht eine .ico-Datei, mit dem PNG stürzt das Fenster ab; icon.ico ist per Pillow aus icon.png erzeugt
    webview.start(icon=str(Path(__file__).with_name("icon.ico" if sys.platform == "win32" else "icon.png")))
