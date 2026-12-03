# Breeze 1-second history: 4 jobs, 2 per ICICI account (owner 3-Dec-2026). Account 2 jobs idle until its keys exist.
$root = "C:\trading\fyers_data_pipeline"
$jobs = @(
  @("N1", "NIFTY",  "2024-11-01", "2026-09-03", "1"),
  @("S1", "SENSEX", "2024-12-28", "2026-09-03", "1"),
  @("N2", "NIFTY",  "2023-01-01", "2024-10-31", "2"),
  @("S2", "SENSEX", "2023-05-01", "2024-12-27", "2")
)
foreach ($j in $jobs) {
  $name = "Breeze1sHist_$($j[0])"
  Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
  $arg = "/c $root\tools\vps\data_tasks\run_breeze_1s_hist.bat " + ($j -join " ")
  $a = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $arg -WorkingDirectory $root
  $s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -Priority 7 -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
  $p = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
  Register-ScheduledTask -TaskName $name -Action $a -Settings $s -Principal $p | Out-Null
  Start-ScheduledTask -TaskName $name
  "$name started: $($j -join ' ')"
}
