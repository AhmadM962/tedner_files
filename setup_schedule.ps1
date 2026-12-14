# =====================================================================
#  One-time setup: run the tender monitor on this PC twice a day
#  (08:00 and 14:30), and as soon as the PC is back if a run was missed
#  because it was off or asleep. No admin rights needed.
#
#     cd C:\tender-monitor
#     powershell -ExecutionPolicy Bypass -File setup_schedule.ps1
#
#  Change the times:  -Times "07:30","13:00","19:00"
#  Remove the task:   Unregister-ScheduledTask -TaskName "SenEye Tender Monitor"
# =====================================================================
param([string[]]$Times = @("08:00", "14:30"))

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { Write-Host "Python was not found on PATH. Install it or open a new PowerShell window." -ForegroundColor Red; exit 1 }

$arg = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Root\run_monitor.ps1`" -Python `"$py`""
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arg -WorkingDirectory $Root
$triggers = $Times | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -RunOnlyIfNetworkAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName "SenEye Tender Monitor" -Action $action -Trigger $triggers -Settings $settings `
    -Principal $principal -Description "Jordan tender monitor (JONEPS + entity websites) - emails new relevant tenders" -Force | Out-Null

$t = Get-ScheduledTask -TaskName "SenEye Tender Monitor"
Write-Host "Scheduled: 'SenEye Tender Monitor' daily at $($Times -join ', ') (catch-up run if the PC was off)." -ForegroundColor Green
Write-Host "Python: $py"
if (-not (Test-Path "$Root\.env")) {
    Write-Host "Next: copy env.example to .env and fill in your email settings, or no email can be sent." -ForegroundColor Yellow
}
Write-Host "Test it now:  Start-ScheduledTask -TaskName 'SenEye Tender Monitor'   (log appears in $Root\logs)"
