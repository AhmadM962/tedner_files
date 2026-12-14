# =====================================================================
#  SenEye phases 3-4: PIPELINE (JONEPS annual procurement plans), DONOR-FUNDED notices and
#  IT BUDGET (Draft General Budget Law, gbd.gov.jo), then the site data.
#  No Claude, read-only. Takes about 5-10 minutes. Safe to run again.
#
#  Run from PowerShell:
#     cd C:\tender-monitor
#     powershell -ExecutionPolicy Bypass -File seneye\overnight_pipeline.ps1
#  Options:
#     -SkipBudget          plans only (the budget changes once a year)
#     -BudgetYear 2028     next year's draft budget, once GBD publishes it
#     -Site C:\SenEye      site folder to rebuild (default C:\SenEye; "" to skip)
#     -Publish             commit and push C:\SenEye\data to GitHub Pages when it changed
#
#  The budget step needs pdftotext (poppler). If it is missing:
#     conda install -c conda-forge poppler      (or winget install oschwartz10612.Poppler)
#  The rest still runs without it.
# =====================================================================
param(
    [switch]$SkipBudget,
    [string]$BudgetYear = "2027",
    [string]$Site = "C:\SenEye",
    [switch]$Publish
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
$rc = Run @("seneye\entities.py")
$rc = Run @("seneye\build_pipeline.py")

Say "source health (daily monitor sources; e-mails only when something needs a look)"
$rc = Run @("seneye\source_health.py", "--email")

if ($Site -and (Test-Path "$Site\tools\build_site_data.py")) {
    Say "4/4 site data -> $Site\data"
    Push-Location $Site
    & python -u tools\build_site_data.py "$Root\seneye" 2>&1 | ForEach-Object { Write-Host "$_"; Add-Content -Path $Log -Value "$_" -Encoding UTF8 }
    if ($Publish) {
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
Say "log: $Log"
