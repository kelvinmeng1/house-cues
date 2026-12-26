; Installs House Cues for the current user only, so it needs no administrator password.
; Built by build_windows.py, which passes VERSION, FILES, ICON and OUT.
Unicode true
ManifestDPIAware true
RequestExecutionLevel user
SetCompressor /SOLID lzma

!include LogicLib.nsh
!include MUI2.nsh
!include x64.nsh

!define UNINSTALL "Software\Microsoft\Windows\CurrentVersion\Uninstall\House Cues"
!define WEBVIEW "Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
!define RUN "$INSTDIR\python\pythonw.exe"
!define ARGUMENTS "-I -m housecues"

Name "House Cues"
OutFile "${OUT}"
; Fixed, because installing and uninstalling both empty this folder.
InstallDir "$LOCALAPPDATA\Programs\House Cues"
VIProductVersion "${VERSION}.0"
VIAddVersionKey ProductName "House Cues"
VIAddVersionKey FileDescription "House Cues installer"
VIAddVersionKey FileVersion "${VERSION}"
VIAddVersionKey LegalCopyright "MIT License"

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_FINISHPAGE_RUN "${RUN}"
!define MUI_FINISHPAGE_RUN_PARAMETERS "${ARGUMENTS}"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

; A running app keeps its files locked, so replacing them would leave a mix of two versions.
!macro CloseFirst
  ${If} ${FileExists} "${RUN}"
    ClearErrors
    Delete "${RUN}"
    ${If} ${Errors}
      MessageBox MB_OK|MB_ICONEXCLAMATION "House Cues is open. Close it, then try again." /SD IDOK
      SetErrorLevel 2
      Quit
    ${EndIf}
  ${EndIf}
!macroend

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "House Cues needs 64-bit Windows." /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section
  !insertmacro CloseFirst
  RMDir /r "$INSTDIR"
  SetOutPath "$INSTDIR"
  File /r "${FILES}"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  SetOutPath "$INSTDIR" ; also the folder the shortcut starts in
  CreateShortcut "$SMPROGRAMS\House Cues.lnk" "${RUN}" "${ARGUMENTS}" "$INSTDIR\icon.ico"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayName" "House Cues"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayIcon" "$INSTDIR\icon.ico"
  WriteRegStr HKCU "${UNINSTALL}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINSTALL}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL}" "NoRepair" 1

  ReadRegStr $0 HKLM "SOFTWARE\WOW6432Node\${WEBVIEW}" "pv"
  ${If} $0 == ""
    ReadRegStr $0 HKCU "Software\${WEBVIEW}" "pv"
  ${EndIf}
  ${If} $0 == ""
    MessageBox MB_YESNO|MB_ICONINFORMATION "House Cues also needs Microsoft Edge WebView2, which this PC does not have. Open Microsoft's download now?" /SD IDNO IDNO skip
    ExecShell "open" "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
    skip:
  ${EndIf}
SectionEnd

Section "Uninstall"
  !insertmacro CloseFirst
  Delete "$SMPROGRAMS\House Cues.lnk"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKCU "${UNINSTALL}"
SectionEnd
