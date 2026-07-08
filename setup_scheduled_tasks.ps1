# ============================================================================
# JobRadar v2 - register the autonomous cycles with Windows Task Scheduler.
#
# YOU run this manually (nothing auto-runs until you do):
#     powershell -ExecutionPolicy Bypass -File C:\JobRadar\setup_scheduled_tasks.ps1
#
# Creates two tasks (idempotent - re-running replaces them):
#   JobRadar-ApplyCycle  weekdays: every 30 min 06:00-12:00, then hourly 12:00-20:00
#   JobRadar-Outreach    nightly 21:00
#
# Remove them later with:
#   Unregister-ScheduledTask -TaskName JobRadar-ApplyCycle -Confirm:$false
#   Unregister-ScheduledTask -TaskName JobRadar-Outreach   -Confirm:$false
# ============================================================================

$ErrorActionPreference = "Stop"
$weekdays = "Monday","Tuesday","Wednesday","Thursday","Friday"

# ---- JobRadar-ApplyCycle ---------------------------------------------------
# Trigger 1: 06:00, repeat every 30 min for 6 h (last fire 11:30/12:00).
$t1 = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At 6:00AM
$t1.Repetition = (New-ScheduledTaskTrigger -Once -At 6:00AM `
    -RepetitionInterval (New-TimeSpan -Minutes 30) `
    -RepetitionDuration (New-TimeSpan -Hours 6)).Repetition

# Trigger 2: 12:00, repeat hourly for 8 h (last fire 20:00).
$t2 = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At 12:00PM
$t2.Repetition = (New-ScheduledTaskTrigger -Once -At 12:00PM `
    -RepetitionInterval (New-TimeSpan -Hours 1) `
    -RepetitionDuration (New-TimeSpan -Hours 8)).Repetition

$applyAction = New-ScheduledTaskAction -Execute "C:\JobRadar\apply_cycle.bat"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 25)

Register-ScheduledTask -TaskName "JobRadar-ApplyCycle" `
    -Trigger $t1,$t2 -Action $applyAction -Settings $settings `
    -Description "JobRadar: tailor queued jobs to ready (subscription session)" -Force

# ---- JobRadar-Outreach -----------------------------------------------------
$t3 = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At 9:00PM
$outreachAction = New-ScheduledTaskAction -Execute "C:\JobRadar\outreach_cycle.bat"

Register-ScheduledTask -TaskName "JobRadar-Outreach" `
    -Trigger $t3 -Action $outreachAction -Settings $settings `
    -Description "JobRadar: nightly outreach Gmail drafts (review before send)" -Force

Write-Host "Registered JobRadar-ApplyCycle and JobRadar-Outreach."
Write-Host "Test one now with:  Start-ScheduledTask -TaskName JobRadar-ApplyCycle"
