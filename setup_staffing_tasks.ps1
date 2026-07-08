# setup_staffing_tasks.ps1
# Registers two Windows Task Scheduler tasks for the Staffing Radar:
#   JobRadar-Staffing-AM  — Mon–Fri 9:30 AM
#   JobRadar-Staffing-PM  — Mon–Fri 9:30 PM
#
# Run once from PowerShell as Administrator:
#   PowerShell -ExecutionPolicy Bypass -File "C:\JobRadar\setup_staffing_tasks.ps1"

$batFile = "C:\JobRadar\run_staffing.bat"

if (-not (Test-Path $batFile)) {
    Write-Error "run_staffing.bat not found at $batFile"
    exit 1
}

$action = New-ScheduledTaskAction -Execute $batFile

$days = @("Monday","Tuesday","Wednesday","Thursday","Friday")

$triggerAM = New-ScheduledTaskTrigger `
    -Weekly `
    -DaysOfWeek $days `
    -At "9:30AM"

$triggerPM = New-ScheduledTaskTrigger `
    -Weekly `
    -DaysOfWeek $days `
    -At "9:30PM"

$settings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) `
    -StartWhenAvailable `
    -RunOnlyIfNetworkAvailable

# Register AM task
Register-ScheduledTask `
    -TaskName    "JobRadar-Staffing-AM" `
    -Action      $action `
    -Trigger     $triggerAM `
    -Settings    $settings `
    -RunLevel    Highest `
    -Force

# Register PM task
Register-ScheduledTask `
    -TaskName    "JobRadar-Staffing-PM" `
    -Action      $action `
    -Trigger     $triggerPM `
    -Settings    $settings `
    -RunLevel    Highest `
    -Force

Write-Host "`n✅ Registered:" -ForegroundColor Green
Write-Host "   JobRadar-Staffing-AM  — Mon-Fri 9:30 AM"
Write-Host "   JobRadar-Staffing-PM  — Mon-Fri 9:30 PM"
Write-Host "`nTo test now, run:"
Write-Host "   Start-ScheduledTask -TaskName 'JobRadar-Staffing-AM'"
Write-Host "   Then check: C:\JobRadar\run_staffing.log"
