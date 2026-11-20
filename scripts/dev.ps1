<#
.SYNOPSIS
  Run EduIntelligence locally on Windows 11 (Docker Desktop): start, status, tests, synthetic
  demo, stop. Local only; it never contacts IlmIldizi and never enables real-data sync.

.DESCRIPTION
  up      Start the stack with docker-compose.yml + docker-compose.dev.yml +
          docker-compose.desktop.yml (API on 127.0.0.1 only). -Build rebuilds images first;
          -DryRun only shows which containers compose would create or recreate.
  status  Containers, health, the 127.0.0.1 binding and the real-data / MFA settings
          (booleans only, never values).
  test    API tests on the isolated databases: PostgreSQL "eduintel_pytest" (dropped and
          recreated by the tests) and the disposable ClickHouse of docker-compose.test.yml
          on 127.0.0.1:8125. Never the stack's ClickHouse or the "eduintel_test" database.
  demo    Pull a SYNTHETIC data source from the built-in simulator into the local stack.
          Without -Source it only lists the synthetic sources (read-only).
  probe   Read-only first contact with an export source: manifest + one small page per
          dataset, validated in memory, nothing imported. -Source <id> probes the built-in
          simulator against a synthetic source; without it the configured source is probed
          (refused while real-data approval is off). Needs an api image that has the command.
  down    Stop the stack's containers. Volumes (databases, models) are never removed; the
          test ClickHouse on 8125 is left running.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 up
  powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 test -Pytest "tests/test_sync.py"
  powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 demo -Source <synthetic-source-id>
#>
param(
  [Parameter(Mandatory = $true, Position = 0)]
  [ValidateSet("up", "status", "test", "demo", "probe", "down")]
  [string]$Command,
  [switch]$Build,
  [switch]$DryRun,
  [string]$Source,
  [int]$Learners = 120,
  [int]$Months = 3,
  [int]$Limit = 100,
  [string]$Pytest = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$ComposeArgs = @("-f", "docker-compose.yml", "-f", "docker-compose.dev.yml", "-f", "docker-compose.desktop.yml")
$TestComposeArgs = @("-p", "eduintel-test", "-f", "docker-compose.test.yml")  # -p is required (see README)
Set-Location $Root

function Write-Step([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }
function Stop-WithError([string]$Text) { Write-Host "ERROR: $Text" -ForegroundColor Red; exit 1 }

function Read-DotEnv {
  # Values stay in memory; this script never prints them.
  $path = Join-Path $Root ".env"
  if (-not (Test-Path $path)) { Stop-WithError ".env not found. Copy .env.example to .env and replace every CHANGE_ME." }
  $values = @{}
  foreach ($line in Get-Content $path) {
    if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
      $value = ($Matches[2] -replace '\s+#.*$', '').Trim().Trim('"')
      $values[$Matches[1]] = $value
    }
  }
  return $values
}

function Assert-Docker {
  docker info *> $null
  if ($LASTEXITCODE -ne 0) { Stop-WithError "Docker is not running. Start Docker Desktop (WSL 2 backend) and retry." }
}

function Assert-SafeConfig($envValues) {
  if ($envValues["EI_JWT_SECRET"] -like "CHANGE_ME*") { Stop-WithError ".env still has CHANGE_ME values." }
  if ($envValues["EI_EDUEXPORT_REAL_DATA_APPROVED"] -eq "true") {
    Stop-WithError "EI_EDUEXPORT_REAL_DATA_APPROVED=true. This development script refuses to run with real-data approval."
  }
  foreach ($key in "EI_BACKUP_HOST_DIR", "EI_KEYRING_HOST_DIR") {
    $dir = $envValues[$key]
    if ($dir -and -not (Test-Path (Split-Path -Qualifier $dir -ErrorAction SilentlyContinue))) {
      Stop-WithError "$key points at a drive that does not exist ($((Split-Path -Qualifier $dir))). Change it in .env (see .env.example)."
    }
  }
}

function Wait-Api([int]$Port) {
  $deadline = (Get-Date).AddMinutes(3)
  while ((Get-Date) -lt $deadline) {
    try {
      Invoke-WebRequest "http://127.0.0.1:$Port/api/v1/auth/me" -UseBasicParsing -TimeoutSec 5 | Out-Null
      return $true
    } catch {
      # 401 = the API answers (no session); anything else = not ready yet.
      if ($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 401) { return $true }
    }
    Start-Sleep -Seconds 3
  }
  return $false
}

function Show-Status($envValues) {
  $port = if ($envValues["HTTP_PORT"]) { $envValues["HTTP_PORT"] } else { "8080" }
  Write-Step "Containers"
  docker compose @ComposeArgs ps --format "table {{.Service}}\t{{.Status}}\t{{.Ports}}"
  Write-Step "Checks"
  $binding = docker compose @ComposeArgs port nginx 80 2>$null
  if ($binding -like "127.0.0.1:*") { Write-Host "API bound to $binding (localhost only)" -ForegroundColor Green }
  elseif ($binding) { Write-Host "WARNING: API bound to $binding - not localhost only" -ForegroundColor Yellow }
  else { Write-Host "nginx is not running" -ForegroundColor Yellow }
  $apiUp = if ($binding) { Wait-Api $port } else { $false }
  Write-Host ("API answering on 127.0.0.1:{0}: {1}" -f $port, $apiUp)
  Write-Host ("Real-data approval: {0}" -f ($envValues["EI_EDUEXPORT_REAL_DATA_APPROVED"] -eq "true"))
  Write-Host ("Export URL configured: {0}" -f [bool]$envValues["EI_EDUEXPORT_URL"])
  Write-Host ("MFA required for privileged roles: {0}" -f ($envValues["EI_REQUIRE_MFA_FOR_PRIVILEGED"] -ne "false"))
  $testCh = docker ps --filter "name=eduintel-test-clickhouse-test" --format "{{.Status}}"
  Write-Host ("Test ClickHouse (127.0.0.1:8125): {0}" -f $(if ($testCh) { $testCh } else { "not running" }))
}

$envValues = Read-DotEnv

switch ($Command) {
  "up" {
    Assert-Docker
    Assert-SafeConfig $envValues
    $upArgs = @("up", "-d")
    if ($Build) { $upArgs += "--build" }
    if ($DryRun) {
      Write-Step "Dry run: what 'up' would change (nothing is started or recreated)"
      # Windows PowerShell turns native stderr into errors; compose writes its plan to stderr.
      $ErrorActionPreference = "Continue"
      $plan = docker compose @ComposeArgs @upArgs --dry-run 2>&1 | ForEach-Object { "$_".Trim() } |
        Where-Object { $_ -match "Recreate$|Create$|Build$" }
      if ($plan) { $plan } else { "Nothing to create or recreate; 'up' would only start stopped containers." }
      exit 0
    }
    Write-Step "Starting the stack (docker-compose.yml + dev + desktop overrides)"
    docker compose @ComposeArgs @upArgs
    if ($LASTEXITCODE -ne 0) { Stop-WithError "docker compose up failed" }
    $port = if ($envValues["HTTP_PORT"]) { $envValues["HTTP_PORT"] } else { "8080" }
    if (-not (Wait-Api $port)) { Stop-WithError "API did not answer on 127.0.0.1:$port within 3 minutes. Run: scripts\dev.ps1 status" }
    Show-Status $envValues
  }
  "status" {
    Assert-Docker
    Show-Status $envValues
  }
  "test" {
    Assert-Docker
    $venv = Join-Path $Root "apps\api\.venv\Scripts\pytest.exe"
    if (-not (Test-Path $venv)) { Stop-WithError "apps\api\.venv is missing. Run: cd apps\api; uv sync" }
    Write-Step "Disposable test ClickHouse on 127.0.0.1:8125"
    docker compose @TestComposeArgs up -d --wait
    if ($LASTEXITCODE -ne 0) { Stop-WithError "test ClickHouse did not start" }
    Write-Step "Stack PostgreSQL (tests create their own database eduintel_pytest)"
    docker compose @ComposeArgs up -d postgres
    $user = $envValues["POSTGRES_USER"]; $password = $envValues["POSTGRES_PASSWORD"]
    $env:EI_TEST_DATABASE_URL = "postgresql+asyncpg://${user}:${password}@127.0.0.1:5442/postgres"
    $env:EI_TEST_DATABASE_NAME = "eduintel_pytest"
    $env:EI_TEST_CLICKHOUSE_HOST = "127.0.0.1"; $env:EI_TEST_CLICKHOUSE_PORT = "8125"
    $env:EI_TEST_CLICKHOUSE_USER = "test"; $env:EI_TEST_CLICKHOUSE_PASSWORD = "test"
    # Never point the tests at a remote export host.
    Remove-Item Env:EI_EDUEXPORT_URL, Env:ILMILDIZI_E2E_URL -ErrorAction SilentlyContinue
    Push-Location (Join-Path $Root "apps\api")
    try {
      Write-Step "pytest $Pytest"
      $pytestArgs = @("-q", "-p", "no:cacheprovider")
      if ($Pytest) { $pytestArgs += $Pytest.Split(" ") }
      & $venv @pytestArgs
      $code = $LASTEXITCODE
    } finally {
      Pop-Location
      Remove-Item Env:EI_TEST_DATABASE_URL -ErrorAction SilentlyContinue
    }
    exit $code
  }
  "demo" {
    Assert-Docker
    Assert-SafeConfig $envValues
    if (-not $Source) {
      Write-Step "Synthetic data sources (read-only listing). Re-run with -Source <id>."
      $list = "import asyncio`nfrom sqlalchemy import select`nfrom eduintel import models`nfrom eduintel.core.config import get_settings`nfrom eduintel.core.db import Database`nfrom eduintel.modules.data_sources.models import DataSource`nasync def main():`n    db = Database(get_settings().database_url.get_secret_value())`n    async with db.sessionmaker() as s:`n        for src in await s.scalars(select(DataSource).where(DataSource.is_synthetic.is_(True))):`n            print(src.id, src.name, 'active' if src.is_active else 'inactive')`n    await db.dispose()`nasyncio.run(main())"
      $list | docker compose @ComposeArgs exec -T api python -
      exit $LASTEXITCODE
    }
    Write-Step "Synthetic sync demo into source $Source ($Learners learners, $Months months)"
    docker compose @ComposeArgs exec -T api eduintel sync demo --source $Source --learners $Learners --months $Months
    exit $LASTEXITCODE
  }
  "probe" {
    Assert-Docker
    $probeArgs = @("sync", "probe", "--limit", "$Limit")
    if ($Source) { $probeArgs += @("--simulator", "--source", $Source) }
    Write-Step "Read-only probe (nothing is imported)"
    docker compose @ComposeArgs exec -T api eduintel @probeArgs
    exit $LASTEXITCODE
  }
  "down" {
    Assert-Docker
    Write-Step "Stopping the stack (containers only; volumes and data are kept)"
    docker compose @ComposeArgs stop
  }
}
