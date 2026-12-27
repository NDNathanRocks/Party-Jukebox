# Installs, checks, updates and removes the real thing. For a throwaway machine (GitHub's): it needs admin rights.
param([Parameter(Mandatory)][string]$Setup)
$ErrorActionPreference = "Stop"
$Setup = (Resolve-Path $Setup).Path
$app = Join-Path $env:ProgramFiles "Party Jukebox"
function Invoke-Quiet([string]$File) {
    $p = Start-Process $File -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -PassThru -Wait
    if ($p.ExitCode) { throw "$File ended with $($p.ExitCode)" }
}
foreach ($round in "install", "install over it") {
    Invoke-Quiet $Setup
    $rule = @(Get-NetFirewallRule -DisplayName "Party Jukebox")
    if ($rule.Count -ne 1) { throw "$($rule.Count) firewall rules after: $round" }
    $from = ($rule | Get-NetFirewallAddressFilter).RemoteAddress
    if ("$from" -ne "LocalSubnet") { throw "the firewall lets in: $from" }
    Write-Host "OK: $round"
}
& "$PSScriptRoot\smoke.ps1" -Exe "$app\PartyJukebox.exe" -Real
foreach ($f in "LICENSE", "THIRD_PARTY_NOTICES.txt") { if (-not (Test-Path "$app\_internal\$f")) { throw "$f is missing" } }
Invoke-Quiet "$app\unins000.exe"
foreach ($i in 1..20) { if (-not (Test-Path "$app\PartyJukebox.exe")) { break }; Start-Sleep 1 }
if (Test-Path "$app\PartyJukebox.exe") { throw "the program is still there" }
if (Get-NetFirewallRule -DisplayName "Party Jukebox" -ErrorAction SilentlyContinue) { throw "the firewall rule is still there" }
Write-Host "OK: removed"
