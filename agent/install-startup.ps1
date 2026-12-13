# Start the Party Jukebox agent automatically when you log in to Windows.
# Run:  powershell -ExecutionPolicy Bypass -File agent\install-startup.ps1
# Undo: powershell -ExecutionPolicy Bypass -File agent\install-startup.ps1 -Remove
param([switch]$Remove)
$startup = [Environment]::GetFolderPath("Startup")
$lnk = Join-Path $startup "Party Jukebox agent.lnk"
if ($Remove) {
    Remove-Item $lnk -ErrorAction SilentlyContinue
    Write-Host "Removed the agent from startup."
    return
}
$shell = New-Object -ComObject WScript.Shell
$s = $shell.CreateShortcut($lnk)
$s.TargetPath = Join-Path $PSScriptRoot "start-agent.cmd"
$s.WorkingDirectory = $PSScriptRoot
$s.WindowStyle = 7  # minimized
$s.Description = "Party Jukebox home agent"
$s.Save()
Write-Host "The agent will start (minimized) every time you log in: $lnk" -ForegroundColor Green
