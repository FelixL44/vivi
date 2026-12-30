"""Check the accepting process on the exact connection before releasing model input."""
import json
import os
import socket
import sys
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import psutil


def _executables() -> set[Path]:
    if sys.platform == "darwin":
        paths = [Path("/Applications/Ollama.app/Contents/Resources/ollama"),
                 Path("/opt/homebrew/bin/ollama"), Path("/usr/local/bin/ollama")]
    elif os.name == "nt":
        paths = [Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/ollama.exe"]
    else:
        paths = [Path("/usr/local/bin/ollama"), Path("/usr/bin/ollama")]
    return {p.resolve() for p in paths if p.is_file()}


def owns_connection(local, remote) -> bool:
    executables = _executables()
    owner = psutil.Process().username()
    for p in psutil.process_iter():
        try:
            if p.name().lower() not in {"ollama", "ollama.exe"} or p.username() != owner:
                continue
            if Path(p.exe()) not in executables:
                continue
            if any(c.laddr == remote and c.raddr == local and c.status == psutil.CONN_ESTABLISHED
                   for c in p.net_connections(kind="tcp")):
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def owns_local_server(local, remote) -> bool:
    """Prüft für lokale OpenAI-kompatible Server (z. B. LM Studio), dass derselbe Benutzer die Verbindung hält (nicht Ollama)."""
    owner = psutil.Process().username()
    uid = os.getuid() if hasattr(os, "getuid") else None
    for p in psutil.process_iter():
        try:
            if p.name().lower() in {"ollama", "ollama.exe"} or p.username() != owner:
                continue
            if uid is not None and hasattr(p, "uids") and p.uids().real != uid:
                continue
            if any(c.laddr == remote and c.raddr == local and c.status == psutil.CONN_ESTABLISHED
                   for c in p.net_connections(kind="tcp")):
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def request_options(body: dict | None = None, *, headers: dict | None = None, ollama_only: bool = True,
                    connected: Callable[[socket.socket], object] | None = None) -> dict:
    """connected bekommt den Socket der geprüften Verbindung (für „Stopp“ im Chat, providers.Abort)."""
    verified = False
    check = owns_connection if ollama_only else owns_local_server
    message = (
        "Vivi konnte die lokale Ollama-Verbindung nicht bestätigen. Bitte die installierte Ollama-App starten."
        if ollama_only else
        "Vivi konnte die lokale Server-Verbindung nicht bestätigen. Läuft der Server unter deinem eigenen Benutzerkonto?"
    )

    def trace(event, info):
        nonlocal verified
        if event != "connection.connect_tcp.complete":
            return
        stream = info["return_value"]
        local = stream.get_extra_info("client_addr")[:2]
        remote = stream.get_extra_info("server_addr")[:2]
        try:
            # TCP connect kann zurückkehren, bevor der Server die Verbindung angenommen hat.
            for delay in (0, 0.02, 0.08):
                time.sleep(delay)
                if check(local, remote):
                    verified = True
                    if connected:
                        connected(stream.get_extra_info("socket"))
                    return
        except (OSError, psutil.Error):
            pass
        raise httpx.ConnectError(message)

    if body is None:
        return {"extensions": {"trace": trace}, "headers": dict(headers or {})}

    data = json.dumps(body, ensure_ascii=False).encode()

    def content():
        if not verified:
            raise httpx.ConnectError(message)
        yield data

    # Content-Length statt chunked: nicht jeder lokale OpenAI-kompatible Server nimmt chunked Anfragen an
    return {"extensions": {"trace": trace}, "content": content(),
            "headers": {"Content-Type": "application/json", "Content-Length": str(len(data)), **(headers or {})}}
