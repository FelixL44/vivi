#!/bin/bash
# Startet Vivi aus dem App-Bundle (aufgerufen von MacOS/Vivi). uv, Python, Bibliotheken und Versionen liegen unter
# ~/Library/Application Support/Vivi, im Bundle wird nie etwas geschrieben (sonst bräche die Signatur).
RES="$(cd "$(dirname "$0")" && pwd)"
SUPPORT="${VIVI_HOME:-$HOME/Library/Application Support/Vivi}"  # anderer Ordner nur für Tests
mkdir -p "$SUPPORT" "$HOME/Library/Logs"
exec >>"$HOME/Library/Logs/Vivi.log" 2>&1
echo "=== $(date '+%Y-%m-%d %H:%M:%S') Start"
# Fremde Python-Umgebungen (conda, venv) dürfen nicht hineinreden
unset VIRTUAL_ENV CONDA_PREFIX PYTHONPATH PYTHONHOME
# Aus dem Finder gestartet kennt eine App nur /usr/bin:/bin; die Claude-CLI liegt meist hier
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

# uv wird beim ersten Start geladen statt mitgeliefert: hielte die DMG unter 25 MiB (Grenze je Datei bei Cloudflare Pages).
# Neue uv-Version: beide Prüfsummen aus dem GitHub-Release (uv-<arch>-apple-darwin.tar.gz.sha256) übernehmen.
UV_VERSION=0.13.4
case "$(uname -m)" in
  arm64) UV_ARCH=aarch64 UV_SHA=e0b1d4743ce64c55d9f0f4a444afa6b81125680070ee04e853fcd0f6c1ebf8f1 ;;
  *) UV_ARCH=x86_64 UV_SHA=7be2dcd316122f4b3e5a0a7889f6248266c14425374e105ff7dc9779184603a6 ;;
esac
export VIVI_HOME="$SUPPORT" VIVI_UV="$SUPPORT/uv-$UV_VERSION/uv" UV_PYTHON_INSTALL_DIR="$SUPPORT/python" \
  UV_CACHE_DIR="$HOME/Library/Caches/Vivi/uv" UV_PYTHON_PREFERENCE=only-managed UV_NO_CONFIG=1 UV_NO_PROGRESS=1

fail() {
  osascript -e 'display dialog "Vivi konnte sich nicht einrichten. Ist das Internet verbunden? Dann öffne Vivi bitte noch einmal." buttons {"OK"} default button 1 with title "Vivi." with icon caution'
  exit 1
}
first_start() {  # einmal Bescheid geben: gleich öffnet der Starter eine Seite mit dem Fortschritt
  [ -n "$NOTIFIED" ] || osascript -e 'display notification "Ich richte mich beim ersten Start ein. Gleich öffnet sich eine Seite mit dem Fortschritt." with title "Vivi."'
  NOTIFIED=1
}

if [ ! -x "$VIVI_UV" ]; then
  first_start
  TMP="$(mktemp -d)"
  curl -fsSL -o "$TMP/uv.tar.gz" "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$UV_ARCH-apple-darwin.tar.gz" \
    && echo "$UV_SHA  $TMP/uv.tar.gz" | shasum -a 256 -c - >/dev/null \
    && tar -xzf "$TMP/uv.tar.gz" -C "$TMP" \
    && mkdir -p "$(dirname "$VIVI_UV")" && mv "$TMP/uv-$UV_ARCH-apple-darwin/uv" "$VIVI_UV"
  rm -rf "$TMP"
  [ -x "$VIVI_UV" ] || fail
fi

PY="$("$VIVI_UV" python find 3.12 2>/dev/null)"
if [ -z "$PY" ]; then  # Python 3.12 (~20 MB); --no-bin: nichts nach ~/.local/bin
  first_start
  "$VIVI_UV" python install --no-bin 3.12 || fail
  PY="$("$VIVI_UV" python find 3.12)"
fi
open -ga Ollama 2>/dev/null
exec "$PY" -I "$RES/launcher.py" --window
