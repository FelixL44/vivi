"""Private session credentials shared with the launcher and local CLI."""
import hashlib
import hmac
import os
import secrets
import tempfile
from pathlib import Path

import httpx


def session_file(data_dir: Path, port: int) -> Path:
    return data_dir / ".studirag" / f"session-{port}"


def publish(path: Path, token: str) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(token)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def proof(token: str, challenge: str) -> str:
    return hmac.new(token.encode(), challenge.encode(), hashlib.sha256).hexdigest()


def new_secret() -> str:
    return secrets.token_hex(32)


def running_token(url: str, data_dir: Path, port: int) -> str | None:
    """Token der laufenden Vivi-Instanz, aber nur, wenn sie per Challenge beweist, dass sie ihn kennt.

    Starter und Skripte senden den Token erst danach: ein fremder Prozess auf dem Port bekommt ihn nie.
    """
    try:
        token = session_file(data_dir, port).read_text()
        challenge = new_secret()
        reply = httpx.get(f"{url}/session-proof/{challenge}", timeout=1, trust_env=False, follow_redirects=False).json()
        if isinstance(reply, str) and hmac.compare_digest(reply.encode(), proof(token, challenge).encode()):
            return token
    except (OSError, httpx.HTTPError, ValueError):
        pass
    return None


def running_instance(data_dir: Path, port: int | None = None, host: str = "127.0.0.1") -> tuple[str, str] | None:
    """(Basis-URL, Sitzungs-Token) einer laufenden, per Challenge bestätigten Vivi-Instanz; findet auch Zufallsports."""
    if port is not None:
        ports = [port]
    else:
        internal = data_dir / ".studirag"
        files = sorted(internal.glob("session-*"), key=lambda p: p.stat().st_mtime, reverse=True) if internal.is_dir() else []
        ports = [int(s) for f in files if (s := f.name.removeprefix("session-")).isdigit() and 1 <= int(s) <= 65535]
    for p in ports:
        url = f"http://{host}:{p}"
        if token := running_token(url, data_dir, p):
            return url, token
    return None

