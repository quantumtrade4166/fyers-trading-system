# Watchdog for the 4 Breeze 1-second history jobs (owner 4-Dec-2026, after all 4 were stopped from outside on 3-Dec ~13:10).
# Runs every 10 min as SYSTEM (task Breeze1sHistWatchdog). For each job not yet "ALL DONE":
#   - task not Running            -> start it
#   - Running but log silent 60+ min -> kill its python (by PID), restart the task
# When all 4 logs say ALL DONE it disables itself.
$root = "C:\trading\fyers_data_pipeline"
$wlog = "$root\logs\breeze_1s_watchdog.log"
$jobs = @{ N1 = "NIFTY 2024-11-01"; S1 = "SENSEX 2024-12-28"; N2 = "NIFTY 2023-01-01"; S2 = "SENSEX 2023-05-01" }
function Write-W($m) { Add-Content -Path $wlog -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $m" }

$done = 0
foreach ($n in $jobs.Keys) {
  $task = "Breeze1sHist_$n"
  $log = "$root\logs\breeze_1s_$n.log"
  if ((Test-Path $log) -and (Select-String -Path $log -SimpleMatch "ALL DONE" -Quiet)) { $done++; continue }
  $t = Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
  if (-not $t) { Write-W "$n task missing"; continue }
  if ($t.State -ne 'Running') {
    Write-W "$n was $($t.State) -> starting"
    Start-ScheduledTask -TaskName $task
    continue
  }
  if (Test-Path $log) {
    $age = ((Get-Date) - (Get-Item $log).LastWriteTime).TotalMinutes
    if ($age -gt 60) {
      $idx, $start = $jobs[$n].Split(' ')
      $procs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -match "download_1s_tofro" -and $_.CommandLine -match "--index $idx" -and $_.CommandLine -match "--start $start" }
      Write-W "$n log silent $([int]$age) min -> killing PIDs $(($procs.ProcessId) -join ',') and restarting"
      foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
      Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
      Start-Sleep 5
      Start-ScheduledTask -TaskName $task
    }
  }
}
if ($done -eq $jobs.Count) {
  Write-W "all 4 jobs ALL DONE -> disabling watchdog"
  Disable-ScheduledTask -TaskName "Breeze1sHistWatchdog" | Out-Null
}
