#!/bin/bash
# Baut eine Testversion von Vivi als ZIP in release/: fertige Oberfläche, ohne Entwicklerdateien und Testdaten.
set -euo pipefail
cd "$(dirname "$0")"
(cd frontend && npm run build)

STAGE="release/Vivi"  # ohne Akzent: unter Windows vertragen manche Programme Sonderzeichen im Pfad schlecht
ZIP="release/Vivi-$(date +%Y-%m-%d).zip"
rm -rf "$STAGE" "$ZIP"
mkdir -p "$STAGE"
rsync -a \
  --exclude=.DS_Store --exclude=/.git --exclude=/.gitignore --exclude=__pycache__ --exclude=.pytest_cache --exclude=.ruff_cache \
  --exclude=/backend/.venv --exclude=/backend/tests --exclude=/backend/studirag/fach/ --exclude=/testdata --exclude=/release --exclude=/release.sh \
  --exclude=.env --exclude=/CLAUDE.md --exclude=/CLAUDE.local.md --exclude=/AGENTS.md --exclude=/.archify --exclude=/training \
  --include=/frontend/ --include='/frontend/dist/***' --exclude='/frontend/*' \
  ./ "$STAGE/"
# ohne AppleDouble-Dateien (._*), damit das ZIP auch unter Windows sauber entpackt
ditto -c -k --norsrc --noextattr --keepParent "$STAGE" "$ZIP"
echo "Fertig: $ZIP ($(du -h "$ZIP" | cut -f1))"
