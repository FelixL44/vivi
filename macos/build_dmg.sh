#!/bin/bash
# Baut die Mac-App als DMG (Intel + Apple Silicon) und das passende Update-Paket:
#   release/Vivi-<version>.dmg   zum Download auf felixlick.me
#   release/Vivi-<version>.zip   Update-Paket (nur backend/ und frontend/dist/)
#   release/latest.json          signiert, nur wenn eine Beschreibung übergeben wird: ./macos/build_dmg.sh "Was neu ist"
# Signieren: VIVI_SIGN_ID="Developer ID Application: Name (TEAMID)". Notarisieren zusätzlich: VIVI_NOTARY_PROFILE=<profil>
# (einmalig: xcrun notarytool store-credentials <profil>). Ohne beides entsteht eine unsignierte Test-DMG.
# Veröffentlichen: VIVI_SITE=<Ordner der Website> (felixlick.me, Cloudflare Pages) legt DMG, Update-Paket und latest.json
# dorthin (vivi/ und vivi/updates/); die Projektseite liest Version und Download-Link aus latest.json. Danach dort committen und pushen.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
VERSION=$(sed -n 's/^version = "\(.*\)"$/\1/p' backend/pyproject.toml | head -1)
OUT="$ROOT/release"
BUILD="$OUT/dmg-build"
APP="$BUILD/Vivi..app"
RES="$APP/Contents/Resources"

[ -f backend/studirag/update-key.pem ] || { echo "Es fehlt backend/studirag/update-key.pem. Einmalig: uv run --project backend python macos/sign_release.py --new-key"; exit 1; }
(cd frontend && npm run build)

rm -rf "$BUILD"
mkdir -p "$APP/Contents/MacOS" "$RES/app/frontend"
# Programmcode ohne Tests, Entwicklerskripte, Umgebung und Jura-Fachpaket (GerLayQA nur nichtkommerziell)
rsync -a --exclude=.venv --exclude=/tests --exclude=/scripts --exclude=__pycache__ --exclude=.pytest_cache \
  --exclude=.ruff_cache --exclude=.DS_Store --exclude=.env --exclude=/studirag/fach/ backend/ "$RES/app/backend/"
rsync -a --exclude=.DS_Store frontend/dist "$RES/app/frontend/"
cp macos/launcher.py macos/start.sh "Vivi..app/Contents/Resources/AppIcon.icns" "$RES/"

clang -O2 -arch arm64 -arch x86_64 -mmacosx-version-min=13.0 -o "$APP/Contents/MacOS/Vivi" macos/stub.c

# LSUIElement: Das Bundle selbst ist nur der Starter; im Dock erscheint das Fenster der App (pywebview, mit Vivis Symbol)
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Vivi.</string>
  <key>CFBundleDisplayName</key><string>Vivi.</string>
  <key>CFBundleIdentifier</key><string>me.felixlick.vivi</string>
  <key>CFBundleExecutable</key><string>Vivi</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>Damit du Fragen an Vivi einsprechen kannst. Die Aufnahme wird nur auf diesem Mac abgeschrieben.</string>
</dict>
</plist>
PLIST

# Update-Paket: dieselben Dateien wie in der App
rm -f "$OUT/Vivi-$VERSION.zip"
mkdir -p "$BUILD/zip/Vivi"
cp -R "$RES/app/backend" "$RES/app/frontend" "$BUILD/zip/Vivi/"
ditto -c -k --norsrc --noextattr --keepParent "$BUILD/zip/Vivi" "$OUT/Vivi-$VERSION.zip"
if [ $# -gt 0 ]; then
  (cd backend && uv run python ../macos/sign_release.py "$*")
fi

# Signatur: innen nach außen. Ohne Developer-ID ad hoc (läuft nur nach Rechtsklick → Öffnen bzw. ohne Quarantäne)
ID="${VIVI_SIGN_ID:--}"
SIGN=(codesign --force --sign "$ID")
# Mikrofon (Frage einsprechen): mit Hardened Runtime nur mit dieser Berechtigung; macOS fragt beim ersten Mal nach
cat > "$BUILD/vivi.entitlements" <<ENT
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>com.apple.security.device.audio-input</key><true/></dict></plist>
ENT
[ "$ID" = "-" ] || SIGN+=(--options runtime --timestamp --entitlements "$BUILD/vivi.entitlements")
"${SIGN[@]}" "$APP"
codesign --verify --strict --deep "$APP"

DMG="$OUT/Vivi-$VERSION.dmg"
rm -f "$DMG"
mkdir -p "$BUILD/dmg"
cp -R "$APP" "$BUILD/dmg/"
ln -s /Applications "$BUILD/dmg/Programme"
hdiutil create -quiet -volname "Vivi" -srcfolder "$BUILD/dmg" -fs HFS+ -format UDZO -ov "$DMG"
if [ "$ID" != "-" ]; then
  codesign --force --sign "$ID" --timestamp "$DMG"
  if [ -n "${VIVI_NOTARY_PROFILE:-}" ]; then
    xcrun notarytool submit "$DMG" --keychain-profile "$VIVI_NOTARY_PROFILE" --wait
    xcrun stapler staple "$DMG"
  fi
fi
if [ "$(stat -f%z "$DMG")" -ge 26214400 ]; then echo "Die DMG ist größer als 25 MiB, Cloudflare Pages liefert sie so nicht aus."; exit 1; fi
if [ -n "${VIVI_SITE:-}" ]; then
  if [ "$ID" = "-" ] || [ -z "${VIVI_NOTARY_PROFILE:-}" ] || [ $# -eq 0 ]; then
    echo "Veröffentlicht wird nur signiert, notarisiert und mit Beschreibung (VIVI_SIGN_ID, VIVI_NOTARY_PROFILE, \"Was neu ist\")."; exit 1
  fi
  mkdir -p "$VIVI_SITE/vivi/updates"
  rm -f "$VIVI_SITE"/vivi/Vivi-*.dmg "$VIVI_SITE"/vivi/updates/Vivi-*.zip  # nur die neueste Version liegt bereit
  cp "$DMG" "$VIVI_SITE/vivi/"
  cp "$OUT/Vivi-$VERSION.zip" "$OUT/latest.json" "$VIVI_SITE/vivi/updates/"
  echo "In die Website gelegt: $VIVI_SITE/vivi/ (dort committen und pushen)"
fi
echo "Fertig: $DMG ($(du -h "$DMG" | cut -f1)), Update-Paket $OUT/Vivi-$VERSION.zip"
[ "$ID" = "-" ] && echo "Hinweis: unsigniert. Für die Veröffentlichung mit VIVI_SIGN_ID und VIVI_NOTARY_PROFILE bauen."
exit 0
