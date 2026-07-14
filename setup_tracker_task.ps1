# JobRadar — register the tracker as an at-logon Scheduled Task + keep-awake.
# Run once from an elevated PowerShell:  powershell -ExecutionPolicy Bypass -File setup_tracker_task.ps1
# After this, the tracker starts automatically at every logon and restarts on failure,
# so the phone can always reach http://<laptop>:8501 (LAN or Tailscale).

$ErrorActionPreference = "Stop"
$taskName = "JobRadar Tracker"
$bat = "C:\JobRadar\run_tracker.bat"

if (-not (Test-Path $bat)) {
    Write-Error "run_tracker.bat not found at $bat"
}

$action = New-ScheduledTaskAction -Execute $bat -WorkingDirectory "C:\JobRadar"
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 2) `
    -ExecutionTimeLimit (New-TimeSpan -Days 3650) `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries

try { Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction Stop } catch {}
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
    -Settings $settings -Description "JobRadar Streamlit tracker on :8501 (phone-reachable)"
Write-Host "Scheduled task '$taskName' registered (at logon, restart x3)."

# Keep the laptop awake on AC power so phone-triggered autofill always works.
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
Write-Host "Sleep/hibernate on AC power disabled."
Write-Host ""
Write-Host "Phone access:"
Write-Host "  Same Wi-Fi:  http://$((Get-NetIPAddress -AddressFamily IPv4 | Where-Object {$_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*'} | Select-Object -First 1 -ExpandProperty IPAddress)):8501"
Write-Host "  Anywhere:    install Tailscale on laptop + phone (same account), then http://<machine-name>:8501"
