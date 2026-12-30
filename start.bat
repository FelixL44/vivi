@echo off
rem Startet Vivi und oeffnet den Browser. Dieses Fenster offen lassen, solange du die App nutzt.
cd /d "%~dp0backend"
rem Python 3.12 liest unter Windows den Projektpfad (.pth) in der falschen Kodierung; mit Umlaut oder Akzent im Pfad
rem fehlt dann das Paket. PYTHONPATH umgeht das (auch fuer den Docling-Kindprozess).
set "PYTHONPATH=%CD%"
if not exist ".venv\Scripts\studirag.exe" (
  echo Vivi ist noch nicht eingerichtet. Siehe ANLEITUNG.md, Abschnitt Windows.
  pause
  exit /b 1
)
".venv\Scripts\studirag.exe"
pause
