# Scheduled peptide watcher. Runs one watch (with a learning round on the first Sunday of the month) and logs output.
# Register (asks nothing, runs weekly Monday 07:00 as the current user):
#   schtasks /Create /TN "PeptideWatch" /SC WEEKLY /D MON /ST 07:00 /TR "powershell -NoProfile -ExecutionPolicy Bypass -File D:\Projects\gauss\scripts\peptide_watch.ps1"
# Remove:
#   schtasks /Delete /TN "PeptideWatch" /F
# Exit code: 0 published, 3 held (a check failed; the atlas was not changed), other = error.

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$env:PYTHONIOENCODING = "utf-8"
$logDir = Join-Path $repo "results\peptide\watch"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir ("run-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".log")

$args = @("run", "peptide-watch")
$today = Get-Date
if ($today.Day -le 7) { $args += "--learn" }   # monthly learning round (about 12 minutes)

& uv @args *> $log
$code = $LASTEXITCODE
Add-Content $log "exit code: $code"
exit $code
