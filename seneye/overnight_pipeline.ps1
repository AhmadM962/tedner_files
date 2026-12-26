# =====================================================================
#  SenEye phases 3-4: PIPELINE (JONEPS annual procurement plans), DONOR-FUNDED notices and
#  IT BUDGET (Draft General Budget Law, gbd.gov.jo), then the site data.
#  No Claude, read-only. Takes about 5-10 minutes. Safe to run again.
#
#  Run from PowerShell:
#     cd C:\tender-monitor
#     powershell -ExecutionPolicy Bypass -File seneye\overnight_pipeline.ps1
#  Since 24 Dec 2026 the run starts with the JONEPS refresh (new tenders, statuses, awards, bidders,
#  documents), so the dashboard's JONEPS figures are at most a week old. That step takes 30-60 minutes.
#
#  Options:
#     -SkipJoneps          skip the JONEPS refresh (plans, donors and site only; 5-10 minutes)
#     -JonepsMinutes 40    time budget for award pages and documents (default 40)
#     -SkipBudget          plans only (the budget changes once a year)
#     -BudgetYear 2028     next year's draft budget, once GBD publishes it
#     -Site C:\SenEye      site folder to rebuild (default C:\SenEye; "" to skip)
#     -Publish             commit and push C:\SenEye\data to GitHub Pages when it changed
#     -EmailBrief          e-mail the weekly brief (top 10, English + Arabic) to EMAIL_TO in .env
#
#  The budget step needs pdftotext (poppler). If it is missing:
#     conda install -c conda-forge poppler      (or winget install oschwartz10612.Poppler)
#  The rest still runs without it.
# =====================================================================
param(
    [switch]$SkipJoneps,
    [int]$JonepsMinutes = 40,
    [switch]$SkipBudget,
    [string]$BudgetYear = "2027",
    [string]$Site = "C:\SenEye",
    [switch]$Publish,
    [switch]$EmailBrief
)

$ErrorActionPreference = "Continue"
$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$Stamp = (Get-Date).ToString("yyyy-MM-dd_HHmm")
New-Item -ItemType Directory -Force "seneye\logs" | Out-Null
$Log = Join-Path $Root "seneye\logs\pipeline_$Stamp.log"

function Say([string]$text) {
    $line = "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $text
    Write-Host $line -ForegroundColor Cyan
    Add-Content -Path $Log -Value $line -Encoding UTF8
}
function Run([string[]]$PyArgs) {
    & python -u -W ignore @PyArgs 2>&1 | ForEach-Object {
        $s = "$_"
        Write-Host $s
        Add-Content -Path $Log -Value $s -Encoding UTF8
    }
    return $LASTEXITCODE
}

# keep the PC awake until this script ends (no admin needed)
try {
    Add-Type -Namespace SenEye -Name Power -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);' -ErrorAction Stop
    [SenEye.Power]::SetThreadExecutionState([uint32]2147483649) | Out-Null
} catch { }

$JonepsOk = $true
if (-not $SkipJoneps) {
    Say "0/4 JONEPS refresh: new tenders and statuses, awards, bidders, documents"
    # backup of the tables this step rewrites; the last 4 backups are kept
    $Bk = "seneye\backup\$Stamp"
    New-Item -ItemType Directory -Force $Bk | Out-Null
    Copy-Item "joneps_data\harvest_live.csv", "seneye\list_args.json", "seneye\accounts.csv" $Bk -ErrorAction SilentlyContinue
    Copy-Item "seneye\data", "seneye\intel" $Bk -Recurse -ErrorAction SilentlyContinue
    Get-ChildItem "seneye\backup" -Directory | Sort-Object Name -Descending | Select-Object -Skip 4 | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

    $rc = Run @("seneye\refresh_joneps.py", "--recent", "--max-details", "600")
    if ($rc -eq 3) {
        # JONEPS itself did not answer (down or in maintenance): one more try after 10 minutes
        Say "JONEPS did not answer - waiting 10 minutes and trying once more"
        Start-Sleep -Seconds 600
        $rc = Run @("seneye\refresh_joneps.py", "--recent", "--max-details", "600")
    }
    if ($rc -ne 0) {
        Say "!! JONEPS list refresh exited with $rc - keeping the existing tender list; award pages skipped (they need JONEPS too)"
        $JonepsOk = $false
    } else {
        $half = [math]::Max(5, [math]::Floor($JonepsMinutes * 0.6))
        $rc = Run @("seneye\harvest_awards.py", "--refresh-stale", "--include-open", "--max-minutes", "$half")
        if ($rc -ne 0) { Say "!! award harvest (core + adjacent) exited with $rc"; $JonepsOk = $false }
        $rc = Run @("seneye\harvest_awards.py", "--tiers", "peripheral", "--refresh-stale", "--no-docs", "--max-minutes", "$([math]::Max(5, $JonepsMinutes - $half))")
        if ($rc -ne 0) { Say "!! award harvest (peripheral) exited with $rc" }
    }
    & python -c "import fitz" 2>$null
    if ($LASTEXITCODE -eq 0) {
        $rc = Run @("seneye\ocr_docs.py", "--max-minutes", "20")
        if ($rc -eq 3) { Say "OCR skipped: Tesseract is not installed" }
    } else { Say "OCR skipped: PyMuPDF is not installed" }
    $rc = Run @("seneye\parse_awards.py")
    if ($rc -ne 0) { Say "!! parse_awards exited with $rc - intel tables are rebuilt from the previous parse"; $JonepsOk = $false }
    $rc = Run @("seneye\tech_stage.py")
    if ($rc -ne 0) { Say "tech_stage exited with $rc - keeping the previous technical-stage bidders" }
} else { Say "0/4 JONEPS refresh skipped" }

Say "1/4 procurement plans (current list + FY by plan number)"
$rc = Run @("seneye\harvest_plans.py")
if ($rc -ne 0) { Say "harvest_plans exited with $rc - continuing with what is cached" }

if (-not $SkipBudget) {
    Say "2/4 draft budget $BudgetYear IT lines"
    if (Get-Command pdftotext -ErrorAction SilentlyContinue) {
        $rc = Run @("seneye\harvest_budget.py", "--year", $BudgetYear)
        if ($rc -ne 0) { Say "harvest_budget exited with $rc" }
    } else {
        Say "pdftotext not found - budget step skipped (see the note at the top of this file)"
    }
} else { Say "2/4 budget skipped" }

Say "3/4 donor-funded notices (World Bank, TED) + accounts + pipeline"
$rc = Run @("seneye\harvest_donors.py")
if ($rc -ne 0) { Say "harvest_donors exited with $rc - keeping the previous donor data" }
$rc = Run @("seneye\harvest_wb_plans.py")
if ($rc -ne 0) { Say "harvest_wb_plans exited with $rc - keeping the previous World Bank plans" }
$rc = Run @("seneye\entities.py")
$rc = Run @("seneye\build_intel.py")
if ($rc -ne 0) { Say "!! build_intel exited with $rc - the site keeps the previous JONEPS tables"; $JonepsOk = $false }
$rc = Run @("seneye\build_pipeline.py")

Say "source health (daily monitor sources; e-mails only when something needs a look)"
$rc = Run @("seneye\source_health.py", "--email")

if ($Site -and (Test-Path "$Site\tools\build_site_data.py")) {
    Say "4/4 site data -> $Site\data"
    Push-Location $Site
    & python -u tools\build_site_data.py "$Root\seneye" 2>&1 | ForEach-Object { Write-Host "$_"; Add-Content -Path $Log -Value "$_" -Encoding UTF8 }
    $BuildRc = $LASTEXITCODE
    if ($BuildRc -eq 0) {
        # weekly top 10 + executive brief: reads the site data just built, adds data\top.csv
        $BriefArgs = @("-u", "$Root\seneye\build_brief.py", "--site", "$Site")
        if ($EmailBrief) { $BriefArgs += "--email" }
        & python @BriefArgs 2>&1 | ForEach-Object { Write-Host "$_"; Add-Content -Path $Log -Value "$_" -Encoding UTF8 }
        if ($LASTEXITCODE -ne 0) { Say "build_brief exited with $LASTEXITCODE - the site keeps last week's top list" }
    }
    $TenderRows = 0
    if (Test-Path "data\tenders.csv") { $TenderRows = (Get-Content "data\tenders.csv" | Measure-Object -Line).Lines - 1 }
    if ($Publish -and ($BuildRc -ne 0 -or $TenderRows -lt 100)) {
        # never push a half-built or empty site
        & git checkout -- data 2>&1 | Out-Null
        Pop-Location
        Say "publish: SKIPPED - site build failed (exit $BuildRc) or tenders.csv has only $TenderRows rows; the live site is unchanged"
    } elseif ($Publish) {
        & git add data 2>&1 | Out-Null
        & git diff --cached --quiet
        if ($LASTEXITCODE -eq 0) {
            Say "publish: no data changes, nothing to push"
        } else {
            $msg = "Pipeline refresh " + (Get-Date -Format "yyyy-MM-dd")
            & git commit -q -m $msg 2>&1 | ForEach-Object { Add-Content -Path $Log -Value "$_" -Encoding UTF8 }
            & git push -q origin HEAD 2>&1 | ForEach-Object { Write-Host "$_"; Add-Content -Path $Log -Value "$_" -Encoding UTF8 }
            if ($LASTEXITCODE -eq 0) { Say "publish: pushed '$msg'" } else { Say "publish: PUSH FAILED (exit $LASTEXITCODE) - run 'git push' in $Site" }
        }
        Pop-Location
    } else {
        Pop-Location
        Say "done. Review, then publish:  cd $Site ; git add data ; git commit -m 'Pipeline + IT budget refresh' ; git push"
    }
} else { Say "4/4 site step skipped" }
try { [SenEye.Power]::SetThreadExecutionState([uint32]2147483648) | Out-Null } catch { }
if (-not $JonepsOk) { Say "NOTE: part of the JONEPS refresh failed - see the lines marked !! above" }
Say "log: $Log"
