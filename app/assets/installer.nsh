; ptPilot's installer additions (electron-builder includes this file). Choices page, and a clean uninstall.
!include nsDialogs.nsh

!ifndef BUILD_UNINSTALLER
Var ptDesk
Var ptTray
Var ptDeskBox
Var ptTrayBox

; After the folder page: two plain choices. Skipped on updates, which keep what the user had.
!macro customPageAfterChangeDir
  Page custom ptChoicesShow ptChoicesLeave

  Function ptChoicesShow
    ${if} ${isUpdated}
      Abort
    ${endif}
    !insertmacro MUI_HEADER_TEXT "A couple of choices" "You can change these later in ptPilot's House rules."
    nsDialogs::Create 1018
    Pop $0
    ${if} $ptDesk == ""
      StrCpy $ptDesk ${BST_CHECKED}
      StrCpy $ptTray ${BST_UNCHECKED}
    ${endif}
    ${NSD_CreateCheckbox} 0 0 100% 12u "Put a ptPilot shortcut on the desktop"
    Pop $ptDeskBox
    ${NSD_SetState} $ptDeskBox $ptDesk
    ${NSD_CreateCheckbox} 0 30u 100% 12u "Wait in the tray and open when Pro Tools opens"
    Pop $ptTrayBox
    ${NSD_SetState} $ptTrayBox $ptTray
    ${NSD_CreateLabel} 12u 44u 95% 30u "ptPilot starts quietly with Windows and pops up when you open Pro Tools. Leave it off to open ptPilot yourself."
    Pop $0
    nsDialogs::Show
  FunctionEnd

  Function ptChoicesLeave
    ${NSD_GetState} $ptDeskBox $ptDesk
    ${NSD_GetState} $ptTrayBox $ptTray
  FunctionEnd
!macroend

; Runs after the shortcuts are made. An empty choice (silent install, update) keeps the defaults.
!macro customInstall
  ${if} $ptDesk == ${BST_UNCHECKED}
    Delete "$newDesktopLink"
  ${endif}
  ${if} $ptTray == ${BST_CHECKED}
    ; ptPilot's data folder is per user, also when installed for everyone.
    SetShellVarContext current
    CreateDirectory "$APPDATA\${PRODUCT_NAME}"
    FileOpen $0 "$APPDATA\${PRODUCT_NAME}\install.json" w
    FileWrite $0 '{"open_with_pro_tools": true}'
    FileClose $0
    ${if} $installMode == "all"
      SetShellVarContext all
    ${endif}
  ${endif}
!macroend
!endif

; Uninstall asks once whether to also forget settings and history. Updates and silent uninstalls keep them.
!macro customUnInstall
  ${ifNot} ${isUpdated}
  ${andIfNot} ${Silent}
    MessageBox MB_YESNO|MB_DEFBUTTON2|MB_ICONQUESTION "Also delete your ptPilot settings, taught words and history?$\r$\n$\r$\nChoose No to keep them for next time." /SD IDNO IDNO ptKeepData
      SetShellVarContext current
      RMDir /r "$APPDATA\${PRODUCT_NAME}"
      ${if} $installMode == "all"
        SetShellVarContext all
      ${endif}
    ptKeepData:
  ${endif}
!macroend
