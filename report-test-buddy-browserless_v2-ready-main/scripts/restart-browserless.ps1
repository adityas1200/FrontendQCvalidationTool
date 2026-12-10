<#
.SYNOPSIS
  Resolve fresh mstr-prod/qa IPs and recreate the compose Browserless service with those pins.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $root

Write-Host "Resolving mstr-prod / mstr-qa via public DNS..." -ForegroundColor Cyan
& (Join-Path $PSScriptRoot "resolve-mstr-hosts.ps1")
if (-not $env:MSTR_PROD_IP -or -not $env:MSTR_QA_IP) {
  throw "resolve-mstr-hosts.ps1 did not set MSTR_PROD_IP / MSTR_QA_IP"
}

Write-Host "Recreating browserless with pins prod=$($env:MSTR_PROD_IP) qa=$($env:MSTR_QA_IP)" -ForegroundColor Cyan
docker compose up -d --force-recreate browserless
if ($LASTEXITCODE -ne 0) { throw "docker compose recreate browserless failed ($LASTEXITCODE)" }

Write-Host "Waiting for Browserless on :3000..." -ForegroundColor Cyan
$deadline = (Get-Date).AddSeconds(90)
do {
  try {
    $code = curl.exe --noproxy "*" -sS -o NUL -w "%{http_code}" "http://127.0.0.1:3000/json/version?token=$($env:BROWSERLESS_TOKEN -replace '^$','local-dev-token')"
    if ($code -eq "200") {
      Write-Host "Browserless ready (HTTP 200)." -ForegroundColor Green
      exit 0
    }
  } catch { }
  Start-Sleep -Seconds 2
} while ((Get-Date) -lt $deadline)

throw "Browserless did not become ready on :3000"
