# =====================================================================
#  SenEye overnight run: tender ARCHIVE from sites outside JONEPS
#  Reads every entity tenders page in seneye\tender_pages.csv:
#  live lists, the shared government template's archive (all pages),
#  and Wayback Machine snapshots since the cut-off date.
#  No Claude, read-only. Safe to stop with Ctrl+C and run again.
#
#  Run from PowerShell:
#     cd C:\tender-monitor
#     powershell -ExecutionPolicy Bypass -File seneye\overnight_archive.ps1
#  Options:
#     -Hours 6            time budget (default 8)
#     -Since 01/01/2024   how far back (default 01/01/2025)
# =====================================================================
param(
    [double]$Hours = 8,
    [string]$Since = "01/01/2025"
)

$ErrorActionPreference = "Continue"
$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$Start = Get-Date
$Stamp = $Start.ToString("yyyy-MM-dd_HHmm")
New-Item -ItemType Directory -Force "seneye\logs" | Out-Null
$Log = "seneye\logs\archive_$Stamp.log"

Add-Type -Namespace SenEye -Name Power2 -MemberDefinition @"
[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);
"@ -ErrorAction SilentlyContinue
[SenEye.Power2]::SetThreadExecutionState([uint32]2147483649) | Out-Null   # keep the PC awake

function Say([string]$text) {
    $line = "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $text
    Write-Host $line -ForegroundColor Cyan
    Add-Content -Path $Log -Value $line -Encoding UTF8
}

function Run([string[]]$PyArgs) {
    & python -u @PyArgs 2>&1 | ForEach-Object {
        $s = "$_"
        Write-Host $s
        Add-Content -Path $Log -Value $s -Encoding UTF8
    }
    return $LASTEXITCODE
}

Say "SenEye archive run started. Budget $Hours h, since $Since. Log: $Log"
if (Test-Path "seneye\data\notices.csv") {
    New-Item -ItemType Directory -Force "seneye\backup\$Stamp" | Out-Null
    Copy-Item "seneye\data\notices*.csv", "seneye\data\notices_progress.json" "seneye\backup\$Stamp" -ErrorAction SilentlyContinue
}

# 1. re-check which entity pages list tenders (a minute; also catches pages that moved)
Say "=== 1 check entity tender pages ==="
Run @("seneye\discover_tender_pages.py") | Out-Null

# 2. harvest live lists + archives + Wayback snapshots
$m = [math]::Max(10, [math]::Floor($Hours * 60) - 10)
Say "=== 2 harvest archive ($m min max) ==="
$rc = Run @("seneye\harvest_archive.py", "--redo", "--since", $Since, "--max-minutes", "$m")
Say "harvest finished, exit code $rc"

[SenEye.Power2]::SetThreadExecutionState([uint32]2147483648) | Out-Null
$total = [math]::Round(((Get-Date) - $Start).TotalHours, 2)
Say "Done in $total h. Results: seneye\data\notices.csv (per source: notices_sources.csv)."
Say "Tell Claude 'archive run finished' to add these to SenEye."
