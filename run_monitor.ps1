# =====================================================================
#  Jordan tender monitor - one run (used by the scheduled task)
#  Self-test first; the monitor runs only if the code checks pass.
#  Log: C:\tender-monitor\logs\monitor_<date>.log (last 60 kept)
#  Run it by hand any time:
#     powershell -ExecutionPolicy Bypass -File C:\tender-monitor\run_monitor.ps1
# =====================================================================
param([string]$Python = "python")

$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

New-Item -ItemType Directory -Force "logs" | Out-Null
$Log = "logs\monitor_{0}.log" -f (Get-Date -Format "yyyy-MM-dd_HHmm")

function Run([string[]]$PyArgs) {
    & $Python -u @PyArgs 2>&1 | ForEach-Object {
        $s = "$_"
        Write-Host $s
        Add-Content -Path $Log -Value $s -Encoding UTF8
    }
    return $LASTEXITCODE
}

Add-Content -Path $Log -Value ("[{0}] run started" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss")) -Encoding UTF8
if (-not (Test-Path ".env")) {
    Add-Content -Path $Log -Value "!! .env not found - tenders are checked but no email can be sent (copy env.example to .env)" -Encoding UTF8
}

$rc = Run @("selftest.py")
if ($rc -ne 0) {
    Add-Content -Path $Log -Value "!! self-test failed (exit $rc) - monitor NOT run, state unchanged" -Encoding UTF8
    Run @("daily_site.py", "--exit", "$rc") | Out-Null   # records the failed run, so the alarm can see it
    exit $rc
}
$rc = Run @("monitor.py")
Add-Content -Path $Log -Value ("[{0}] monitor finished, exit code {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $rc) -Encoding UTF8

# open-tender pages and the sign of life on the SenEye site (never changes the monitor's result)
Run @("daily_site.py", "--exit", "$rc") | Out-Null

# keep the last 60 logs
Get-ChildItem "logs\monitor_*.log" | Sort-Object LastWriteTime -Descending | Select-Object -Skip 60 | Remove-Item -ErrorAction SilentlyContinue
exit $rc
