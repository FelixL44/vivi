#!/bin/bash
# Einmalige Einrichtung von Vivi, technischer Teil (Python und Lesemodelle). Ollama und die Sprachmodelle richtet
# Vivi danach selbst in der App mit ihr ein.
cd "$(dirname "$0")" || exit 1
pause() { read -rp "Zum Schließen Enter drücken …"; }
echo "=== Hallo, ich bin Vivi! ==="
echo "Ich richte mich jetzt ein. Das dauert ein paar Minuten, danach öffne ich mich von selbst."
echo

# macOS markiert heruntergeladene Dateien; ohne die Markierung startet die App später ohne Rückfragen
xattr -dr com.apple.quarantine . 2>/dev/null

if [ ! -f frontend/dist/index.html ]; then
  echo "In diesem Ordner fehlt die Oberfläche (frontend/dist). Bitte eine fertige Version von Vivi besorgen."
  pause; exit 1
fi

UV_VERSION=0.13.4
case "$(uname -m)" in
  arm64) UV_ARCH=aarch64 UV_SHA=e0b1d4743ce64c55d9f0f4a444afa6b81125680070ee04e853fcd0f6c1ebf8f1 ;;
  *) UV_ARCH=x86_64 UV_SHA=7be2dcd316122f4b3e5a0a7889f6248266c14425374e105ff7dc9779184603a6 ;;
esac
UV="$HOME/.local/bin/uv"
if [ ! -x "$UV" ]; then
  echo "Installiere uv (lädt Python und die Programmbibliotheken) …"
  TMP="$(mktemp -d)"
  curl -fsSL -o "$TMP/uv.tar.gz" "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$UV_ARCH-apple-darwin.tar.gz" \
    && echo "$UV_SHA  $TMP/uv.tar.gz" | shasum -a 256 -c - >/dev/null \
    && tar -xzf "$TMP/uv.tar.gz" -C "$TMP" \
    && mkdir -p "$HOME/.local/bin" && mv "$TMP/uv-$UV_ARCH-apple-darwin/uv" "$UV"
  rm -rf "$TMP"
  [ -x "$UV" ] || { echo "Das hat nicht geklappt. Ist das Internet verbunden?"; pause; exit 1; }
fi

cd backend || exit 1
echo "Installiere Programmbibliotheken (einige Minuten) …"
"$UV" sync --frozen --no-dev || { echo "Die Installation ist fehlgeschlagen."; pause; exit 1; }
"$UV" run --no-sync studirag --setup || { pause; exit 1; }

echo
echo "Fertig! Ich öffne mich jetzt, den Rest machen wir zusammen."
echo "Später startest du mich mit einem Doppelklick auf „Vivi.“ in diesem Ordner."
echo "Tipp: Zieh „Vivi.“ in dein Dock, dann bin ich immer griffbereit."
open "../Vivi..app"
pause
