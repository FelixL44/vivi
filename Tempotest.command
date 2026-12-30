#!/bin/bash
# Misst, wie schnell Vivi auf diesem Laptop ist (5–30 Minuten). Lädt dafür einmalig ein kleineres
# Vergleichsmodell (ca. 2 GB). Es werden keine eigenen Unterlagen benutzt oder verschickt.
cd "$(dirname "$0")/backend" || exit 1
pause() { read -rp "Zum Schließen Enter drücken …"; }
if [ ! -x .venv/bin/python ]; then echo "Bitte zuerst „Einrichten.command“ ausführen."; pause; exit 1; fi
open -ga Ollama 2>/dev/null; sleep 3
for model in qwen2.5:3b; do
  echo "Lade Vergleichsmodell $model (falls noch nicht vorhanden) …"
  curl -s http://127.0.0.1:11434/api/pull -d "{\"model\":\"$model\",\"stream\":false}" >/dev/null || { echo "Ollama läuft nicht."; pause; exit 1; }
done
HF_HUB_OFFLINE=1 .venv/bin/python scripts/tempotest.py --modelle qwen2.5:7b,qwen2.5:3b 2>/dev/null
echo
echo "Bitte die letzte Zeile (beginnt mit TEMPOTEST) kopieren und weitergeben."
pause
