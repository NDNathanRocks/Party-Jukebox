# Does the packaged program run?  smoke.ps1 -Exe path\PartyJukebox.exe [-Real]
# -Real also starts it the way hosts do (real catalogue, looking for Pear). Not on a PC with a party's Pear on it.
param([Parameter(Mandatory)][string]$Exe, [switch]$Real)
$ErrorActionPreference = "Stop"
function Test-Run([string[]]$Options, [bool]$WantPlayer) {
    $data = Join-Path ([IO.Path]::GetTempPath()) ("jukebox-smoke-" + [guid]::NewGuid())
    $p = Start-Process $Exe -ArgumentList (@("--headless", "--data-dir", "`"$data`"") + $Options) -PassThru
    try {
        $health = $null
        foreach ($i in 1..60) {
            Start-Sleep 1
            if ($p.HasExited) { throw "it stopped by itself (exit code $($p.ExitCode))" }
            try {
                $port = (Get-Content "$data\settings.json" -Raw | ConvertFrom-Json).port
                $health = Invoke-RestMethod "http://localhost:$port/healthz" -TimeoutSec 5
                if ($health.agent -and ($health.player -or -not $WantPlayer)) { break }
            } catch { $health = $null }
        }
        if (-not $health -or -not $health.agent -or ($WantPlayer -and -not $health.player)) { throw "not healthy: $($health | ConvertTo-Json -Compress)" }
        foreach ($path in "/", "/tv", "/host", "/setup") {
            $page = Invoke-WebRequest "http://localhost:$port$path" -UseBasicParsing
            if ($page.Content -notmatch 'id="root"') { throw "$path is not the app" }
        }
        $log = Get-Content "$data\jukebox.log" -Raw
        if ($log -match "Traceback|ModuleNotFoundError|no Windows song clock|no Windows volume") { throw "something is missing from the package" }
        Write-Host "OK: $($Options -join ' ') on port $port"
    } catch {
        if (Test-Path "$data\jukebox.log") { Get-Content "$data\jukebox.log" -Tail 60 | Write-Host }
        throw
    } finally {
        if (-not $p.HasExited) { $p | Stop-Process -Force; $p.WaitForExit() }
        Remove-Item $data -Recurse -Force -ErrorAction SilentlyContinue
    }
}
Test-Run @("--player", "mock", "--catalog", "fake") $true
if ($Real) { Test-Run @() $false }
