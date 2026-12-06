# install_vps.ps1 -- Charts Terminal on the VPS: scheduled task + tunnel hostname. Run as Administrator:
#   powershell -NoProfile -ExecutionPolicy Bypass -File C:\trading\fyers_data_pipeline\charts_terminal\install_vps.ps1
#
# 0. Pre-flight: python packages, node, port 47710 free (or already ours). Stops on a problem.
# 1. Task "ChartsTerminal" (SYSTEM): boot + every 5 min, one instance. A hand-started server is
#    stopped first, by PID, so the task owns the port.
# 2. Tunnel: adds charts.trading.contact -> http://127.0.0.1:47710 to .cloudflared\config.yml (other
#    hostnames untouched, backup kept), validates, routes DNS, restarts cloudflared (other pages blink).
#    Safe before Cloudflare Access covers the name: the server refuses every outside visitor without a
#    valid Access token (charts_terminal\access.py).
# ASCII only.
$ErrorActionPreference = 'Continue'
$repo = 'C:\trading\fyers_data_pipeline'
$bat = "$repo\charts_terminal\run_charts_terminal.bat"
$host_ = 'charts.trading.contact'
$port = 47710
$cfdir = 'C:\Users\Administrator\.cloudflared'
$cf = 'C:\Program Files (x86)\cloudflared\cloudflared.exe'
Set-Location $repo                      # the import check below needs the repo folder

# -- 0. pre-flight --
$py = "$repo\.venv\Scripts\python.exe"
$chk = & $py -c "import importlib.util as u;print(','.join(m for m in ['fastapi','uvicorn','kiteconnect','pandas','pyarrow','numpy','jwt','dotenv','websockets'] if u.find_spec(m) is None) or 'ok')"
"packages missing: $chk"
if ($chk -ne 'ok') { 'STOP: install the missing packages first (owner OK needed)'; exit 1 }
$node = Get-Command node -ErrorAction SilentlyContinue
if ($node) { "node: $(& node --version)" } else { 'WARNING: node missing - indicator alerts will report it' }
$imp = & $py -c "import charts_terminal.server as s;print('import ok')" 2>&1 | Select-Object -Last 1
"server import: $imp"
if ("$imp" -ne 'import ok') { 'STOP: server does not import'; exit 1 }
$busy = netstat -ano | Select-String 'LISTENING' | Select-String ":$port "
if ($busy) {
    $ownPid = ($busy[0].Line -split '\s+')[-1]
    $own = Get-CimInstance Win32_Process -Filter "ProcessId=$ownPid" -EA SilentlyContinue
    if ($own.CommandLine -notlike '*charts_terminal.server*') { "STOP: port $port used by PID $ownPid ($($own.Name))"; exit 1 }
}

# -- 1. task --
$a = New-ScheduledTaskAction -Execute $bat -WorkingDirectory $repo
$boot = New-ScheduledTaskTrigger -AtStartup; $boot.Delay = 'PT60S'
$every = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$p = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$s = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable `
     -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName 'ChartsTerminal' -Action $a -Trigger @($boot, $every) -Principal $p -Settings $s -Force | Out-Null
'task: ChartsTerminal registered'

Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like '*charts_terminal.server*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; "stopped hand-started server PID $($_.ProcessId)" }
Start-Sleep 2
Start-ScheduledTask -TaskName 'ChartsTerminal'
$ok = $false
foreach ($i in 1..45) {
    Start-Sleep 2
    try { $h = Invoke-RestMethod -Uri "http://127.0.0.1:$port/api/status" -TimeoutSec 3; $ok = $true; break } catch {}
}
if ($ok) { "server up: now $($h.now_ist) kite=$($h.kite) ($($h.kite_error)) live=$($h.live | ConvertTo-Json -Compress)" }
else { 'STOP: server not answering after 90 s - see logs\charts_terminal_stdout.log'; Get-Content "$repo\logs\charts_terminal_stdout.log" -Tail 20 -EA SilentlyContinue; exit 1 }
try { $r = Invoke-WebRequest -Uri "http://127.0.0.1:$port/" -Headers @{ 'Host' = $host_; 'Cf-Ray' = 'test' } -UseBasicParsing -TimeoutSec 5; "LOCK FAILED: outside request got $($r.StatusCode)" }
catch { "lock check: outside request without token -> $($_.Exception.Response.StatusCode.value__) (403 expected)" }

# -- 2. tunnel hostname --
$cfg = Get-Content "$cfdir\config.yml" -Raw
if ($cfg -notmatch [regex]::Escape($host_)) {
    Copy-Item "$cfdir\config.yml" "$cfdir\config.yml.bak_$(Get-Date -Format yyyyMMdd_HHmmss)"
    $cfg = $cfg -replace '(\s*- service: http_status:404)', "`r`n  - hostname: $host_`r`n    service: http://127.0.0.1:$port`$1"
    Set-Content "$cfdir\config.yml" $cfg -Encoding ascii -NoNewline
    "tunnel: added $host_ (backup kept)"
} else { "tunnel: $host_ already in config.yml" }
$v = (& $cf tunnel --config "$cfdir\config.yml" ingress validate 2>&1 | Out-String).Trim()
"validate: $v"
if ($v -notmatch '\bOK\b') { 'STOP: config invalid - restore the backup; cloudflared NOT restarted'; exit 1 }
$id = ([regex]::Match($cfg, 'tunnel:\s*([0-9a-f-]{36})')).Groups[1].Value
& $cf tunnel route dns $id $host_ 2>&1 | ForEach-Object { "  dns | $_" }
Get-Process cloudflared -EA SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force; "stopped cloudflared PID $($_.Id)" }
Start-ScheduledTask 'CloudflaredTunnel'
Start-Sleep 10
"cloudflared running: " + [bool](Get-Process cloudflared -EA SilentlyContinue)
