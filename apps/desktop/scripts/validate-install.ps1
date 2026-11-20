<#
.SYNOPSIS
  Install / scheduled task / update / uninstall validation for the EduIntelligence desktop
  installer (docs/DESKTOP_OPERATIONS.md §5). Run it on a clean Windows VM or Windows Sandbox,
  never on a workstation that already holds a stack you care about.

.DESCRIPTION
  Automated: silent per-user install, file and registry checks, the window security
  self-test, --ensure-stack with no stack folder (exit 2), reinstall over the same version
  (update path keeps the scheduled task), silent uninstall, and the task being removed.
  Manual (the script pauses): switching "Start the services automatically" on in
  Settings, because the task is created only through the app's confirmation dialog.

  It changes nothing outside the current user's profile and never touches Docker.
  Exit code 0 when every check passed, 1 otherwise.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File validate-install.ps1 -Installer .\EduIntelligence-Setup-0.1.0.exe
#>
param(
  [Parameter(Mandatory = $true)][string]$Installer,
  [switch]$SkipManual
)

$ErrorActionPreference = "Stop"
$TaskName = "\EduIntelligence\EnsureStack"
$InstallDir = Join-Path $env:LOCALAPPDATA "Programs\EduIntelligence"
$Exe = Join-Path $InstallDir "EduIntelligence.exe"
$Uninstaller = Join-Path $InstallDir "Uninstall EduIntelligence.exe"
$AppData = Join-Path $env:APPDATA "EduIntelligence"
$EnsureLog = Join-Path $AppData "logs\ensure-stack.log"
$script:Failures = 0

function Write-Check([string]$Name, [bool]$Ok, [string]$Detail = "") {
  if ($Ok) { Write-Host "PASS  $Name" -ForegroundColor Green }
  else { Write-Host "FAIL  $Name $Detail" -ForegroundColor Red; $script:Failures++ }
}

function Test-Task { schtasks.exe /Query /TN $TaskName *> $null; return $LASTEXITCODE -eq 0 }

function Wait-Until([scriptblock]$Condition, [int]$Seconds = 120) {
  $deadline = (Get-Date).AddSeconds($Seconds)
  while ((Get-Date) -lt $deadline) { if (& $Condition) { return $true }; Start-Sleep -Seconds 2 }
  return $false
}

function Install-App {
  $p = Start-Process -FilePath $Installer -ArgumentList "/S" -Wait -PassThru
  return ($p.ExitCode -eq 0) -and (Wait-Until { Test-Path $Exe } 120)
}

function Invoke-App([string[]]$Arguments) {
  $out = Join-Path $env:TEMP "ei-validate-out.txt"
  $p = Start-Process -FilePath $Exe -ArgumentList $Arguments -Wait -PassThru -RedirectStandardOutput $out
  $text = if (Test-Path $out) { Get-Content $out -Raw } else { "" }
  Remove-Item $out -ErrorAction SilentlyContinue
  return @{ Code = $p.ExitCode; Output = $text }
}

if (-not (Test-Path $Installer)) { throw "Installer not found: $Installer" }
$Installer = (Resolve-Path $Installer).Path
if ((Test-Path $Exe) -or (Test-Task)) {
  throw "EduIntelligence is already installed for this user; run this on a clean machine."
}

$sig = Get-AuthenticodeSignature $Installer
Write-Host "INFO  installer signature: $($sig.Status) (unsigned until a code-signing certificate exists)"

# 1. Install
Write-Check "silent per-user install" (Install-App)
Write-Check "installed under %LOCALAPPDATA%\Programs" (Test-Path $Exe)
Write-Check "uninstaller present" (Test-Path $Uninstaller)
$uninstallKey = Get-ChildItem "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall" |
  Where-Object { (Get-ItemProperty $_.PSPath).DisplayName -like "EduIntelligence*" }
Write-Check "Apps & features entry (HKCU, no machine-wide key)" ($null -ne $uninstallKey)
Write-Check "packaged desktop UI" (Test-Path (Join-Path $InstallDir "resources\ui\desktop\index.html"))
Write-Check "no scheduled task before the user enables it" (-not (Test-Task))

# 2. Security self-test (hidden window; needs no other instance running)
Get-Process EduIntelligence -ErrorAction SilentlyContinue | Stop-Process -Force
$r = Invoke-App @("--self-test")
Write-Check "window security self-test" (($r.Code -eq 0) -and ($r.Output -match "SELF-TEST PASS")) $r.Output

# 3. Ensure mode without a stack folder: exits 2, never touches Docker
$r = Invoke-App @("--ensure-stack")
Write-Check "--ensure-stack without stack folder exits 2" ($r.Code -eq 2) "exit $($r.Code)"
Write-Check "ensure-stack log written" ((Test-Path $EnsureLog) -and ((Get-Content $EnsureLog -Raw) -match "exit code 2"))

# 4. Scheduled task (manual: the app creates it only after a native confirmation)
if (-not $SkipManual) {
  Write-Host ""
  Write-Host "MANUAL  Start EduIntelligence, choose a stack folder (Settings > Background services),"
  Write-Host "        switch on 'Start the services automatically', confirm, then quit from the tray."
  Read-Host "Press Enter when done" | Out-Null
  Write-Check "scheduled task created" (Test-Task)
  if (Test-Task) {
    $xml = [xml](schtasks.exe /Query /TN $TaskName /XML | Out-String)
    $action = $xml.Task.Actions.Exec
    Write-Check "task runs the installed exe" ($action.Command -eq $Exe) $action.Command
    Write-Check "task argument is --ensure-stack" ($action.Arguments -eq "--ensure-stack") $action.Arguments
    Write-Check "task runs with least privilege" ($xml.Task.Principals.Principal.RunLevel -eq "LeastPrivilege")
    Write-Check "logon + 6-hour triggers" (($null -ne $xml.Task.Triggers.LogonTrigger) -and ($xml.Task.Triggers.TimeTrigger.Repetition.Interval -eq "PT6H"))
  }
}
$hadTask = Test-Task

# 5. Update path: reinstall over the existing version keeps settings and the task
Write-Check "reinstall over existing version" (Install-App)
if (-not $SkipManual) { Write-Check "settings kept after update" (Test-Path (Join-Path $AppData "settings.json")) }
if ($hadTask) { Write-Check "scheduled task kept after update" (Test-Task) }

# 6. Uninstall
Get-Process EduIntelligence -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Process -FilePath $Uninstaller -ArgumentList "/S" -Wait | Out-Null
Write-Check "program files removed" (Wait-Until { -not (Test-Path $Exe) } 120)
Write-Check "scheduled task removed" (-not (Test-Task))
Write-Check "settings and logs kept (%APPDATA%\EduIntelligence)" (Test-Path $AppData)

Write-Host ""
if ($script:Failures -eq 0) { Write-Host "ALL CHECKS PASSED" -ForegroundColor Green; exit 0 }
Write-Host "$($script:Failures) CHECK(S) FAILED" -ForegroundColor Red
exit 1
