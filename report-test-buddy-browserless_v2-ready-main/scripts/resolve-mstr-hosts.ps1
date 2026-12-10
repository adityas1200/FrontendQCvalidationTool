<#
.SYNOPSIS
  Resolve live mstr-prod / mstr-qa A records via public DNS (avoids stale Docker --add-host pins).

.OUTPUTS
  Writes MSTR_PROD_IP and MSTR_QA_IP into the caller's environment and prints them.
  Exit 1 if either host cannot be resolved.
#>
[CmdletBinding()]
param(
  [string]$DnsServer = "8.8.8.8"
)

$ErrorActionPreference = "Stop"

function Resolve-FirstA([string]$HostName) {
  # nslookup writes "Non-authoritative answer" to stderr; do not treat as failure.
  $prev = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  $out = (& nslookup $HostName $DnsServer 2>&1 | ForEach-Object { "$_" }) -join "`n"
  $ErrorActionPreference = $prev
  # Windows nslookup may print "Address:" (single) or "Addresses:" (multi / CNAME target).
  $addrs = [regex]::Matches($out, '(?im)(?:^|\s)Addresses?:\s*((?:\d+\.\d+\.\d+\.\d+\s*)+)') |
    ForEach-Object {
      [regex]::Matches($_.Groups[1].Value, '\d+\.\d+\.\d+\.\d+') | ForEach-Object { $_.Value }
    } |
    Where-Object { $_ -and $_ -ne $DnsServer }
  # Also catch indented continuation lines under Addresses:
  if (-not $addrs -or $addrs.Count -eq 0) {
    $addrs = [regex]::Matches($out, '\b(\d+\.\d+\.\d+\.\d+)\b') |
      ForEach-Object { $_.Groups[1].Value } |
      Where-Object { $_ -ne $DnsServer } |
      Select-Object -Unique
  }
  if (-not $addrs -or @($addrs).Count -eq 0) {
    throw "No A record for $HostName via $DnsServer. Output:`n$out"
  }
  return @($addrs)[0]
}

$prod = Resolve-FirstA "mstr-prod.bayer.com"
$qa = Resolve-FirstA "mstr-qa.bayer.com"

$env:MSTR_PROD_IP = $prod
$env:MSTR_QA_IP = $qa

Write-Host "MSTR_PROD_IP=$prod"
Write-Host "MSTR_QA_IP=$qa"

# Machine-readable for callers that capture stdout.
Write-Output "MSTR_PROD_IP=$prod"
Write-Output "MSTR_QA_IP=$qa"
