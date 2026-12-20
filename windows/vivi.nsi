; Windows-Installer für Vivi. Wird auf dem Mac gebaut: windows/build_setup.sh (makensis).
; Ohne Adminrechte nach %LOCALAPPDATA%\Programs\Vivi; uv, Python und Versionen lädt start.ps1 beim ersten Start.
; Unsigniert (Entscheidung 16.12.2026): Windows warnt einmal, „Weitere Informationen“ → „Trotzdem ausführen“.
Unicode true
!include "MUI2.nsh"
!ifndef VERSION | STAGE | OUTFILE
  !error "Aufruf: makensis -DVERSION=… -DSTAGE=… -DOUTFILE=… vivi.nsi"
!endif

Name "Vivi."
OutFile "${OUTFILE}"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\Vivi"
SetCompressor /SOLID lzma
BrandingText "Vivi ${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=1031 "ProductName" "Vivi."
VIAddVersionKey /LANG=1031 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=1031 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=1031 "FileDescription" "Vivi. Installation"
VIAddVersionKey /LANG=1031 "CompanyName" "Félix Lick"
VIAddVersionKey /LANG=1031 "LegalCopyright" "Félix Lick"

!define MUI_ICON "${STAGE}\icon.ico"
!define MUI_UNICON "${STAGE}\icon.ico"
!define MUI_FINISHPAGE_TITLE "Vivi ist installiert"
!define MUI_FINISHPAGE_TEXT "Beim ersten Start richtet sich Vivi ein. Nach etwa einer Minute öffnet sich im Browser eine Seite mit dem Fortschritt. Danach startest du Vivi über das Startmenü."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Vivi jetzt starten"
!define MUI_FINISHPAGE_RUN_FUNCTION StartVivi
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "German"

!define POWERSHELL "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe"
!define START_ARGS '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "$INSTDIR\start.ps1"'
!define UNINST "Software\Microsoft\Windows\CurrentVersion\Uninstall\Vivi"

Section
  SetOutPath "$INSTDIR"
  RMDir /r "$INSTDIR\app"  ; eine neuere Version ersetzt die mitgelieferte vollständig
  File /r "${STAGE}\*"
  CreateShortcut "$SMPROGRAMS\Vivi.lnk" "${POWERSHELL}" '${START_ARGS}' "$INSTDIR\icon.ico" 0 SW_SHOWMINIMIZED
  CreateShortcut "$DESKTOP\Vivi.lnk" "${POWERSHELL}" '${START_ARGS}' "$INSTDIR\icon.ico" 0 SW_SHOWMINIMIZED
  WriteUninstaller "$INSTDIR\Deinstallieren.exe"
  WriteRegStr HKCU "${UNINST}" "DisplayName" "Vivi."
  WriteRegStr HKCU "${UNINST}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINST}" "Publisher" "Félix Lick"
  WriteRegStr HKCU "${UNINST}" "DisplayIcon" "$INSTDIR\icon.ico"
  WriteRegStr HKCU "${UNINST}" "UninstallString" '"$INSTDIR\Deinstallieren.exe"'
  WriteRegDWORD HKCU "${UNINST}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST}" "NoRepair" 1
SectionEnd

Function StartVivi
  Exec '"${POWERSHELL}" ${START_ARGS}'
FunctionEnd

Section "Uninstall"
  Delete "$SMPROGRAMS\Vivi.lnk"
  Delete "$DESKTOP\Vivi.lnk"
  RMDir /r "$INSTDIR"
  RMDir /r "$LOCALAPPDATA\Vivi"  ; uv, Python, Versionen, Protokoll; die Unterlagen in StudiRAG bleiben
  DeleteRegKey HKCU "${UNINST}"
SectionEnd
