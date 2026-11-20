; EduIntelligence NSIS hooks (docs/DESKTOP_ARCHITECTURE.md §15).
;
; Uninstall removes only what the installer or the app created for this user: the program
; files (electron-builder) and the \EduIntelligence\EnsureStack scheduled task.
; It never touches the Docker stack, its volumes (databases, models, backups) or
; %APPDATA%\EduIntelligence (settings and logs; deleteAppDataOnUninstall is false).
; An update runs the old uninstaller with --updated: the task is kept, because it points
; at the same installed EduIntelligence.exe.

!macro customUnInstall
  ${ifNot} ${isUpdated}
    nsExec::Exec '"$SYSDIR\schtasks.exe" /Delete /TN "\EduIntelligence\EnsureStack" /F'
    Pop $0
  ${endIf}
!macroend
