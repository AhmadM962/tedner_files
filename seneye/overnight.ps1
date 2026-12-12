# =====================================================================
#  SenEye overnight run
#  Collects fresh JONEPS data and rebuilds the SenEye intel tables.
#  No Claude, no login on JONEPS, read-only. Safe to stop with Ctrl+C
#  and run again - every step resumes where it stopped.
#
#  Run from PowerShell:
#     cd C:\tender-monitor
#     powershell -ExecutionPolicy Bypass -File seneye\overnight.ps1
#  Options:
#     -Hours 8      total time budget (default 11)
#     -NoOcr        skip reading the scanned PDFs
#     -NoPeripheral skip award data for out-of-scope IT tenders
# =====================================================================
param(
    [double]$Hours = 11,
    [switch]$NoOcr,
    [switch]$NoPeripheral
)

$ErrorActionPreference = "Continue"
$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$Start = Get-Date
$End = $Start.AddHours($Hours)
$Stamp = $Start.ToString("yyyy-MM-dd_HHmm")
New-Item -ItemType Directory -Force "seneye\logs" | Out-Null
$Log = "seneye\logs\overnight_$Stamp.log"

# --- keep the PC awake while this window is open (no admin needed) ---
Add-Type -Namespace SenEye -Name Power -MemberDefinition @"
[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);
"@
[SenEye.Power]::SetThreadExecutionState([uint32]2147483649) | Out-Null   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED

function Say([string]$text) {
    $line = "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $text
    Write-Host $line -ForegroundColor Cyan
    Add-Content -Path $Log -Value $line -Encoding UTF8
}

function MinutesLeft([int]$reserve = 0) {
    [math]::Max(0, [math]::Floor(($End - (Get-Date)).TotalMinutes) - $reserve)
}

$Results = [ordered]@{}
function Step([string]$Name, [string[]]$PyArgs) {
    Say "=== $Name ==="
    $t = Get-Date
    & python -u @PyArgs 2>&1 | ForEach-Object {
        $s = "$_"
        Write-Host $s
        Add-Content -Path $Log -Value $s -Encoding UTF8
    }
    $code = $LASTEXITCODE
    $mins = [math]::Round(((Get-Date) - $t).TotalMinutes, 1)
    $Results[$Name] = "exit $code, $mins min"
    Say "--- $Name finished: exit code $code, $mins min"
    return $code
}

Say "SenEye overnight run started. Budget: $Hours h (until $($End.ToString('HH:mm'))). Log: $Log"

# --- 0. backup of the tables this run will rewrite ---
$Bk = "seneye\backup\$Stamp"
New-Item -ItemType Directory -Force $Bk | Out-Null
Copy-Item "joneps_data\harvest*.csv" $Bk -ErrorAction SilentlyContinue
Copy-Item "seneye\list_args.json", "seneye\accounts.csv" $Bk -ErrorAction SilentlyContinue
Copy-Item "seneye\data", "seneye\intel" $Bk -Recurse -ErrorAction SilentlyContinue
Say "backup written to $Bk"

# --- 1. refresh the JONEPS list: new tenders + status changes ---
$rc = Step "1 refresh JONEPS list" @("seneye\refresh_joneps.py")
if ($rc -ne 0) { Say "!! list refresh failed - continuing with the existing harvest files" }

# --- 2. in-scope tenders: award data (new + those whose results came out) and the specs of open ones ---
$m = MinutesLeft 120
if ($m -gt 10) {
    Step "2 awards + specs: core + adjacent" @("seneye\harvest_awards.py", "--refresh-stale", "--include-open", "--max-minutes", "$m") | Out-Null
}

# --- 3. award data for out-of-scope IT tenders (no documents) ---
#     their award lines can reveal in-scope kit (e.g. "computers" tender won with FortiGates),
#     and they fill in competitor profiles
if (-not $NoPeripheral) {
    $m = MinutesLeft 90
    if ($m -gt 10) {
        Step "3 awards: peripheral IT" @("seneye\harvest_awards.py", "--tiers", "peripheral", "--refresh-stale", "--no-docs", "--max-minutes", "$m") | Out-Null
    }
}

# --- 4. parse everything collected so far ---
Step "4 parse awards + documents" @("seneye\parse_awards.py") | Out-Null
Step "5 entities" @("seneye\entities.py") | Out-Null
Step "6 build intel" @("seneye\build_intel.py") | Out-Null

# --- 7. OCR the scanned documents with the remaining time ---
if (-not $NoOcr) {
    & python -c "import fitz" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Say "installing PyMuPDF for OCR ..."
        & python -m pip install --quiet pymupdf 2>&1 | ForEach-Object { Add-Content -Path $Log -Value "$_" -Encoding UTF8 }
    }
    $m = MinutesLeft 25
    if ($m -gt 10) {
        $rc = Step "7 OCR scanned documents" @("seneye\ocr_docs.py", "--max-minutes", "$m")
        if ($rc -eq 3) {
            Say "!! OCR skipped: Tesseract is not installed. One-time fix: winget install --id UB-Mannheim.TesseractOCR"
        } else {
            Step "8 parse again (with OCR text)" @("seneye\parse_awards.py") | Out-Null
            Step "9 build intel again" @("seneye\build_intel.py") | Out-Null
        }
    } else {
        Say "no time left for OCR"
    }
}

# --- summary ---
[SenEye.Power]::SetThreadExecutionState([uint32]2147483648) | Out-Null      # let the PC sleep again
$total = [math]::Round(((Get-Date) - $Start).TotalHours, 2)
Say "=== SUMMARY (total $total h) ==="
foreach ($k in $Results.Keys) { Say ("  {0,-34} {1}" -f $k, $Results[$k]) }
if (Test-Path "seneye\data\parse_report.txt") {
    Get-Content "seneye\data\parse_report.txt" -Encoding UTF8 -TotalCount 8 | ForEach-Object { Say "  $_" }
}
Say "Done. Tell Claude 'overnight run finished' so the dashboard can be refreshed with the new intel files."
