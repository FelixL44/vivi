#!/bin/bash
# Baut den Windows-Installer release/Vivi-<version>-Setup.exe (NSIS; läuft auf dem Mac: brew install makensis).
# Veröffentlichen: VIVI_SITE=<Ordner der Website> legt ihn nach vivi/, dazu Update-Paket und latest.json derselben
# Version aus ./macos/build_dmg.sh "Was neu ist" (die braucht keine Apple-Signatur). Danach die Website pushen.
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION=$(sed -n 's/^version = "\(.*\)"$/\1/p' backend/pyproject.toml | head -1)
OUT="$PWD/release"
STAGE="$OUT/win-build"
SETUP="$OUT/Vivi-$VERSION-Setup.exe"
command -v makensis >/dev/null || { echo "NSIS fehlt. Einmalig: brew install makensis"; exit 1; }
[ -f backend/studirag/update-key.pem ] || { echo "Es fehlt backend/studirag/update-key.pem."; exit 1; }
(cd frontend && npm run build)

rm -rf "$STAGE"
mkdir -p "$STAGE/app/frontend"
# Programmcode wie in der DMG: ohne Tests, Entwicklerskripte, Umgebung und Jura-Fachpaket
rsync -a --exclude=.venv --exclude=/tests --exclude=/scripts --exclude=__pycache__ --exclude=.pytest_cache \
  --exclude=.ruff_cache --exclude=.DS_Store --exclude=.env --exclude=/studirag/fach/ backend/ "$STAGE/app/backend/"
rsync -a --exclude=.DS_Store frontend/dist "$STAGE/app/frontend/"
cp macos/launcher.py windows/start.ps1 backend/studirag/icon.ico "$STAGE/"
LC_ALL=en_US.UTF-8 makensis -V2 -DVERSION="$VERSION" -DSTAGE="$STAGE" -DOUTFILE="$SETUP" windows/vivi.nsi
if [ "$(stat -f%z "$SETUP")" -ge 26214400 ]; then echo "Der Installer ist größer als 25 MiB, Cloudflare liefert ihn so nicht aus."; exit 1; fi

if [ -n "${VIVI_SITE:-}" ]; then
  FEED_VERSION=$(python3 -c 'import base64, json, sys; print(json.loads(base64.b64decode(json.load(open(sys.argv[1]))["payload"]))["version"])' "$OUT/latest.json" 2>/dev/null || true)
  if [ "$FEED_VERSION" != "$VERSION" ] || [ ! -f "$OUT/Vivi-$VERSION.zip" ]; then
    echo "Erst ./macos/build_dmg.sh \"Was neu ist\" (Update-Paket und latest.json für $VERSION)."; exit 1
  fi
  mkdir -p "$VIVI_SITE/vivi/updates"
  rm -f "$VIVI_SITE"/vivi/Vivi-*-Setup.exe "$VIVI_SITE"/vivi/updates/Vivi-*.zip  # nur die neueste Version liegt bereit
  cp "$SETUP" "$VIVI_SITE/vivi/"
  cp "$OUT/Vivi-$VERSION.zip" "$OUT/latest.json" "$VIVI_SITE/vivi/updates/"
  echo "In die Website gelegt: $VIVI_SITE/vivi/ (dort committen und pushen)"
fi
echo "Fertig: $SETUP ($(du -h "$SETUP" | cut -f1)), unsigniert"
