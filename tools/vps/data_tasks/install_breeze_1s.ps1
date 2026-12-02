$root = "C:\trading\fyers_data_pipeline"
foreach ($ix in "NIFTY","SENSEX") {
  $name = "Breeze1s_$ix"
  Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
  $a = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c $root\tools\vps\data_tasks\run_breeze_1s.bat $ix" -WorkingDirectory $root
  $s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -Priority 7 -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
  $p = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
  Register-ScheduledTask -TaskName $name -Action $a -Settings $s -Principal $p | Out-Null
  Start-ScheduledTask -TaskName $name
  "$name started"
}
