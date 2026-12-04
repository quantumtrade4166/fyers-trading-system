# Registers Breeze1sHistWatchdog: every 10 min (and at boot) restart any stopped / stuck Breeze 1-second history job.
$root = "C:\trading\fyers_data_pipeline"
$name = "Breeze1sHistWatchdog"
Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
$a = New-ScheduledTaskAction -Execute "powershell.exe" `
  -Argument "-NoProfile -ExecutionPolicy Bypass -File $root\tools\vps\data_tasks\breeze_1s_hist_watchdog.ps1" -WorkingDirectory $root
$t1 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 10)
$t2 = New-ScheduledTaskTrigger -AtStartup
$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
$p = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName $name -Action $a -Trigger @($t1, $t2) -Settings $s -Principal $p | Out-Null
"$name registered"
