@echo off
rem Einmalige Einrichtung von Vivi unter Windows, technischer Teil. Ollama und die Sprachmodelle richtet Vivi danach in der App ein.
rem shortcut: auf echtem Windows noch nicht getestet, nur die Mac-Einrichtung (Einrichten.command)
cd /d "%~dp0"
echo === Hallo, ich bin Vivi! ===
echo Ich richte mich jetzt ein. Das dauert ein paar Minuten, danach oeffne ich mich von selbst.

if not exist "frontend\dist\index.html" (
  echo In diesem Ordner fehlt die Oberflaeche. Bitte eine fertige Version von Vivi besorgen.
  pause
  exit /b 1
)

set "UV=%USERPROFILE%\.local\bin\uv.exe"
set "UV_VERSION=0.13.4"
set "UV_SHA=ccec7508a07d9933d7cb1261880633efcf1f30d6e6eddab21823f1dae6f23225"
if not exist "%UV%" (
  echo Installiere uv, laedt Python und die Programmbibliotheken ...
  powershell -ExecutionPolicy ByPass -c "$ProgressPreference='SilentlyContinue'; $d=Join-Path $env:TEMP ('vivi-uv-'+[guid]::NewGuid()); New-Item -ItemType Directory -Path $d | Out-Null; $z=Join-Path $d 'uv.zip'; try { Invoke-WebRequest -UseBasicParsing -Uri ('https://github.com/astral-sh/uv/releases/download/'+$env:UV_VERSION+'/uv-x86_64-pc-windows-msvc.zip') -OutFile $z -ErrorAction Stop; if ((Get-FileHash $z -Algorithm SHA256).Hash.ToLower() -ne $env:UV_SHA) { exit 1 }; Expand-Archive -Path $z -DestinationPath $d -Force; New-Item -ItemType Directory -Force -Path (Split-Path $env:UV) | Out-Null; Move-Item -Force (Join-Path $d 'uv.exe') $env:UV } finally { Remove-Item -Recurse -Force $d -ErrorAction SilentlyContinue }"
)
if not exist "%UV%" (
  echo Das hat nicht geklappt. Ist das Internet verbunden?
  pause
  exit /b 1
)

cd backend
rem Python 3.12 liest unter Windows den Projektpfad (.pth) in der falschen Kodierung; mit Umlaut oder Akzent im Pfad
rem fehlt dann das Paket. PYTHONPATH umgeht das (auch fuer den Docling-Kindprozess).
set "PYTHONPATH=%CD%"
echo Installiere Programmbibliotheken, das dauert einige Minuten ...
"%UV%" sync --frozen --no-dev || (echo Die Installation ist fehlgeschlagen. & pause & exit /b 1)
"%UV%" run --no-sync studirag --setup || (pause & exit /b 1)

echo.
echo Fertig! Ich oeffne mich jetzt im Browser, den Rest machen wir zusammen.
echo Spaeter startest du mich mit Doppelklick auf start.bat in diesem Ordner.
start "" "%~dp0start.bat"
pause
