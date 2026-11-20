<#
.SYNOPSIS
  Put the IlmIldizi export credential into the local stack's .env without showing it.

.DESCRIPTION
  Prompts for the "key_id:secret" line from /root/eduexport-handover.txt (input hidden), or
  reads it from -PairFile (a copy of that file; delete it afterwards),
  writes EI_EDUEXPORT_URL / _KEY_ID / _SECRET / _SOURCE_ID and forces
  EI_EDUEXPORT_REAL_DATA_APPROVED=false. Other lines are kept; a backup of .env is written
  next to it, readable only by you. Nothing secret is printed. -Apply recreates api and
  worker so the values take effect. Real-data approval is a separate, later step.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\set-eduexport-credentials.ps1 -Apply
#>
param(
  [string]$Url = "https://ilmildizi.uz",
  [string]$SourceId = "",
  [string]$EnvPath = "",
  [string]$PairFile = "",
  [switch]$Apply
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if (-not $EnvPath) { $EnvPath = Join-Path $Root ".env" }
if (-not (Test-Path $EnvPath)) { throw ".env not found: $EnvPath" }
if ($Url -notmatch '^https://[A-Za-z0-9.-]+(:\d+)?$') { throw "Url must be https://host (no path)" }

if ($PairFile) {
  # The handover file copied from the server; delete it after this script succeeds.
  $pair = (Get-Content $PairFile -TotalCount 1).Trim()
} else {
  $secure = Read-Host "Paste key_id:secret (input hidden)" -AsSecureString
  $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
  try { $pair = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr).Trim() }
  finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}
if ($pair -notmatch '^([A-Za-z0-9_-]{3,64}):(\S{32,})$') { throw "expected key_id:secret with a secret of at least 32 characters" }
$keyId = $Matches[1]; $secret = $Matches[2]

$lines = [System.Collections.Generic.List[string]](Get-Content $EnvPath)
function Set-EnvLine([string]$Name, [string]$Value) {
  for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match "^$Name=") { $lines[$i] = "$Name=$Value"; return }
  }
  $lines.Add("$Name=$Value")
}
if (-not $SourceId) {
  $existing = ($lines | Where-Object { $_ -match '^EI_EDUEXPORT_SOURCE_ID=' }) -replace '^EI_EDUEXPORT_SOURCE_ID=', ''
  $SourceId = "$existing".Trim()
}
if ($SourceId -notmatch '^[0-9a-fA-F-]{36}$') { throw "EI_EDUEXPORT_SOURCE_ID is missing; pass -SourceId <real source id>" }

$backup = "$EnvPath.bak-$(Get-Date -Format yyyyMMddTHHmmss)"
Copy-Item $EnvPath $backup
Set-EnvLine "EI_EDUEXPORT_URL" $Url
Set-EnvLine "EI_EDUEXPORT_KEY_ID" $keyId
Set-EnvLine "EI_EDUEXPORT_SECRET" $secret
Set-EnvLine "EI_EDUEXPORT_SOURCE_ID" $SourceId
Set-EnvLine "EI_EDUEXPORT_REAL_DATA_APPROVED" "false"
[IO.File]::WriteAllLines($EnvPath, $lines)
$secret = $null; $pair = $null
foreach ($file in $EnvPath, $backup) {
  icacls $file /inheritance:r /grant:r "${env:USERNAME}:(R,W)" | Out-Null
  if ($LASTEXITCODE -ne 0) {
    Write-Warning "Could not restrict access to $file (icacls exit $LASTEXITCODE); other local accounts may read it. Fix its permissions by hand."
  }
}
Write-Host "Export configured for $Url (key id $keyId); real-data approval stays false."
Write-Host "Backup: $backup (contains secrets; delete it once the connection works)."
if ($Apply) {
  Set-Location $Root
  docker compose -f docker-compose.yml -f docker-compose.dev.yml -f docker-compose.desktop.yml up -d --no-deps --no-build api worker
}
