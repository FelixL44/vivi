# Startet Vivi unter Windows (Verknüpfung im Startmenü, ohne Fenster). uv, Python und Versionen liegen unter
# %LOCALAPPDATA%\Vivi, im Programmordner wird nichts geschrieben (wie macos/start.sh).
# Datei mit UTF-8-BOM speichern: Windows PowerShell 5.1 liest sie sonst als ANSI und zerlegt die Umlaute.
$ProgressPreference = 'SilentlyContinue'  # Invoke-WebRequest ist mit Fortschrittsbalken sehr langsam
$Res = $PSScriptRoot
$Support = if ($env:VIVI_HOME) { $env:VIVI_HOME } else { Join-Path $env:LOCALAPPDATA 'Vivi' }
New-Item -ItemType Directory -Force -Path $Support | Out-Null
$Log = Join-Path $Support 'Vivi.log'
function Write-Log([string]$text) { $text | Out-File -Append -Encoding utf8 -FilePath $Log }
Write-Log "=== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') Start"

# uv fest wie am Mac; neue Version: Prüfsumme aus dem GitHub-Release (uv-x86_64-pc-windows-msvc.zip.sha256) übernehmen
$UvVersion = '0.13.4'
$UvSha = 'ccec7508a07d9933d7cb1261880633efcf1f30d6e6eddab21823f1dae6f23225'
$Uv = Join-Path $Support "uv-$UvVersion\uv.exe"
foreach ($name in 'VIRTUAL_ENV', 'CONDA_PREFIX', 'PYTHONPATH', 'PYTHONHOME') { Remove-Item "Env:$name" -ErrorAction SilentlyContinue }
$env:VIVI_HOME = $Support
$env:VIVI_UV = $Uv
$env:UV_PYTHON_INSTALL_DIR = Join-Path $Support 'python'
$env:UV_CACHE_DIR = Join-Path $Support 'cache'
$env:UV_PYTHON_PREFERENCE = 'only-managed'
$env:UV_NO_CONFIG = '1'
$env:UV_NO_PROGRESS = '1'

function Fail([string]$why) {
  Write-Log "Einrichtung fehlgeschlagen: $why"
  Add-Type -AssemblyName PresentationFramework
  [System.Windows.MessageBox]::Show('Vivi konnte sich nicht einrichten. Ist das Internet verbunden? Dann öffne Vivi bitte noch einmal.', 'Vivi.') | Out-Null
  exit 1
}

if (-not (Test-Path $Uv)) {
  $zip = Join-Path $env:TEMP "vivi-uv-$UvVersion.zip"
  try {
    Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-x86_64-pc-windows-msvc.zip" -OutFile $zip -ErrorAction Stop
  } catch { Fail "uv laden: $_" }
  if ((Get-FileHash $zip -Algorithm SHA256).Hash.ToLower() -ne $UvSha) { Remove-Item $zip; Fail 'Prüfsumme von uv stimmt nicht' }
  Expand-Archive -Path $zip -DestinationPath (Split-Path $Uv) -Force
  Remove-Item $zip
}
$py = & $Uv python find 3.12 2>$null
if (-not $py) {
  & $Uv python install --no-bin 3.12 2>&1 | ForEach-Object { Write-Log "$_" }
  if ($LASTEXITCODE -ne 0) { Fail 'Python installieren' }
  $py = & $Uv python find 3.12
}
# pythonw: ohne Konsolenfenster; Ausgaben schreibt der Starter selbst ins Protokoll
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
Start-Process -FilePath $pyw -ArgumentList @('-I', "`"$Res\launcher.py`"", '--window') -WorkingDirectory $Res
