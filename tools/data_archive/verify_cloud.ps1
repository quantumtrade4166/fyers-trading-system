# verify_cloud.ps1 -- HOME PC side of the VPS data archive (task VPSArchiveCloudCheck, every 6 h while signed in).
# One scp down (the VPS's pending manifests), check every file against Google's cloud via D:\My Drive,
# one scp up (verified manifests). The VPS deletes a day only after this check AND its own re-check.
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$work = Join-Path $env:LOCALAPPDATA 'vps_archive_check'
$pending = Join-Path $work 'pending'
$verified = Join-Path $work 'verified'
$logf = Join-Path $work 'verify.log'
New-Item -ItemType Directory -Force $pending, $verified | Out-Null
function Log($m) { Add-Content -Path $logf -Value ("{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $m) -Encoding utf8 }

Remove-Item (Join-Path $pending '*') -Force -ErrorAction SilentlyContinue
$start = Get-Date
& scp -q -o ConnectTimeout=20 -o BatchMode=yes 'vps:C:/trading/ops/archive/pending/*.json' $pending 2>$null
$n = @(Get-ChildItem $pending -Filter *.json).Count
if ($n -eq 0) { Log 'nothing staged on the VPS (or VPS unreachable)'; exit 0 }
$py = 'G:\fyers_data_pipeline\.venv\Scripts\python.exe'
$out = & $py -I (Join-Path $here 'verify_cloud.py') $pending $verified 2>&1
$out | ForEach-Object { Log $_ }
$ok = @(Get-ChildItem $verified -Filter *.json | Where-Object { $_.LastWriteTime -ge $start })   # verified this run (older ones were already sent)
if ($ok.Count) {
  & scp -q -o ConnectTimeout=20 -o BatchMode=yes ($ok.FullName) 'vps:C:/trading/ops/archive/verified/' 2>$null
  if ($LASTEXITCODE -eq 0) { Log ("sent {0} verified day(s) to the VPS" -f $ok.Count) } else { Log 'upload of verified manifests FAILED - will check again next run'; $ok | Remove-Item -Force -ErrorAction SilentlyContinue }
}
Log ("checked {0} staged day(s), {1} verified" -f $n, $ok.Count)
