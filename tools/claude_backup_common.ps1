# claude_backup_common.ps1  --  Shared config + helpers for the Claude backup system.
# Dot-sourced by backup_claude.ps1 (daily full reconcile) and
# sync_claude_live.ps1 (continuous live mirror). Single source of truth.

# ---- Sources ----------------------------------------------------------------
$script:ClaudeCli  = Join-Path $env:USERPROFILE ".claude"
$script:Projects   = Join-Path $script:ClaudeCli "projects"
# 7-Dec-2026: the app moved its data to AppData\Local\Claude-Data\claude_<pkg> (old MSIX path kept as fallback)
$script:AppData    = @("C:\Users\PC\AppData\Local\Claude-Data\claude_pzs8sxrjxfjjc",
                       "C:\Users\PC\AppData\Local\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Roaming\Claude") |
                     Where-Object { Test-Path (Join-Path $_ "claude-code-sessions") } | Select-Object -First 1
$script:Account    = "54037dfb-2850-4ab5-a96a-4bb6854d9966"
$script:Org        = "8d5e313b-51a3-4d77-8984-f01123ff97ed"
$script:OrgDir     = Join-Path $script:AppData ("claude-code-sessions\{0}\{1}" -f $script:Account, $script:Org)
$script:DesktopCfg = Join-Path $script:AppData "claude_desktop_config.json"

# Dirs inside ~/.claude that are regenerable noise -- never backed up.
$script:ExcludeDirs = @("shell-snapshots", "telemetry", "cache", "session-env", "statsig", "tasks")

# ---- Destinations: always local G:, plus Google Drive when mounted ----------
function Get-BackupBases {
    $bases = @("G:\ClaudeBackups")          # local second-drive copy (always)
    $gd = $null
    foreach ($c in @((Join-Path $env:USERPROFILE "My Drive"), "H:\My Drive", "G:\My Drive")) {
        if (Test-Path $c) { $gd = $c; break }
    }
    if (-not $gd) {
        Get-PSDrive -PSProvider FileSystem -ErrorAction SilentlyContinue | ForEach-Object {
            if (($_.Description -match "Google") -or ($_.DisplayRoot -match "Google")) {
                $cand = Join-Path "$($_.Name):\" "My Drive"
                if (Test-Path $cand) { $gd = $cand }
            }
        }
    }
    if ($gd) { $bases += $gd }               # Google Drive (cloud) copy when present
    return $bases
}

# ---- Copy files WITHOUT locking them -----------------------------------------
# 7-Dec-2026: robocopy / Copy-Item open the source so that nobody else may write while they read. Claude
# appends to the live session .jsonl (70+ MB) all the time, so every minute's copy made Claude's write fail:
# "Part of this session couldn't be saved because another program had its file open". These files are now
# read with FileShare ReadWrite+Delete, which never blocks the writer.
function Copy-Unlocked([string]$Src, [string]$Dst) {
    $tmp = "$Dst.copying"
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Dst))
    $in = [IO.File]::Open($Src, [IO.FileMode]::Open, [IO.FileAccess]::Read,
                          [IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete)
    try {
        $out = [IO.File]::Open($tmp, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::None)
        try { $in.CopyTo($out, 1MB) } finally { $out.Close() }
    } finally { $in.Close() }
    if ([IO.File]::Exists($Dst)) { [IO.File]::Delete($Dst) }
    [IO.File]::Move($tmp, $Dst)
    [IO.File]::SetLastWriteTimeUtc($Dst, [IO.File]::GetLastWriteTimeUtc($Src))
}

# Copy every *.jsonl under $SrcRoot that is new/changed (size or time), skipping excluded dirs. -> count, errors
# Paths too long for PowerShell 5.1 (>= 248 chars) go through robocopy instead: those are old scratch-workspace
# sessions nobody writes to, so a brief read lock there blocks nothing.
function Sync-LiveFiles([string]$SrcRoot, [string]$DstRoot, [string[]]$ExcludeDirs) {
    $n = 0; $err = 0
    $rootLen = (Get-Item -LiteralPath $SrcRoot).FullName.TrimEnd('\').Length + 1
    Get-ChildItem -LiteralPath $SrcRoot -Recurse -File -Filter "*.jsonl" -ErrorAction SilentlyContinue | ForEach-Object {
        $rel = $_.FullName.Substring($rootLen)
        if ($ExcludeDirs -contains $rel.Split('\')[0]) { return }
        $dst = Join-Path $DstRoot $rel
        if ($dst.Length -ge 240) {
            $null = robocopy $_.DirectoryName (Split-Path $dst) $_.Name /R:1 /W:1 /NFL /NDL /NP /NJH /NJS
            if ($LASTEXITCODE -ge 8) { $err++ } elseif ($LASTEXITCODE -eq 1) { $n++ }
            return
        }
        $d = Get-Item -LiteralPath $dst -ErrorAction SilentlyContinue
        if ($d -and $d.Length -eq $_.Length -and $d.LastWriteTimeUtc -eq $_.LastWriteTimeUtc) { return }
        try { Copy-Unlocked $_.FullName $dst; $n++ } catch { $err++ }
    }
    return @($n, $err)
}

# ---- One sync pass to every destination -------------------------------------
# $mirror = $true  -> robocopy /MIR (full reconcile, propagates deletions)
# $mirror = $false -> additive incremental (/E, never deletes; safe for live)
function Invoke-ClaudeSync {
    param([bool]$Mirror = $false, [scriptblock]$Logger = { param($m) Write-Output $m })

    $bases = Get-BackupBases
    $mode = @("/E"); if ($Mirror) { $mode = @("/MIR") }
    $rcArgs = $mode + @("/R:1", "/W:1", "/NFL", "/NDL", "/NP", "/NJH", "/NJS")

    foreach ($base in $bases) {
        $dest = Join-Path $base "ClaudeBackup"
        New-Item -ItemType Directory -Force -Path $dest | Out-Null

        # 1+2. transcripts + config
        #    session transcripts (*.jsonl) are copied unlocked below, never by robocopy
        $null = robocopy $script:ClaudeCli (Join-Path $dest "claude") /XD $script:ExcludeDirs /XF "*.jsonl" "*.copying" @rcArgs
        $c1 = $LASTEXITCODE
        $live = Sync-LiveFiles $script:ClaudeCli (Join-Path $dest "claude") $script:ExcludeDirs
        if ($live[1]) { $c1 = [Math]::Max($c1, 8) }
        # 3. desktop sidebar index (tiny json files only)
        $null = robocopy $script:OrgDir (Join-Path $dest ("desktop-index\{0}\{1}" -f $script:Account, $script:Org)) "local_*.json" @rcArgs
        $c2 = $LASTEXITCODE
        # 4. desktop MCP config (single file; NOT the OAuth-bearing config.json)
        if (Test-Path $script:DesktopCfg) {
            $cfgDest = Join-Path $dest "desktop-config"
            New-Item -ItemType Directory -Force -Path $cfgDest | Out-Null
            try { Copy-Unlocked $script:DesktopCfg (Join-Path $cfgDest "claude_desktop_config.json") } catch {}
        }
        # 5. CLI config files that live OUTSIDE ~/.claude (global state, MCP, trust)
        $homeDest = Join-Path $dest "home"
        New-Item -ItemType Directory -Force -Path $homeDest | Out-Null
        foreach ($hf in @(".claude.json", ".claude.json.backup", ".mcp.json")) {
            $hsrc = Join-Path $env:USERPROFILE $hf
            if (Test-Path $hsrc) { try { Copy-Unlocked $hsrc (Join-Path $homeDest $hf) } catch {} }
        }
        # 6. Self-contained recovery kit: the scripts + runbook, so the backup can be
        #    restored using ONLY this folder (no GitHub access needed).
        $kitSrc = $PSScriptRoot
        if ($kitSrc -and (Test-Path $kitSrc)) {
            $null = robocopy $kitSrc (Join-Path $dest "recovery-kit") "*.ps1" "*.py" "*.md" /R:1 /W:1 /NFL /NDL /NP /NJH /NJS
        }
        $tag = if ($base -like "*My Drive*") { "GoogleDrive" } else { "local" }
        $lv = if ($live[0] -or $live[1]) { " live=$($live[0]) copied/$($live[1]) failed" } else { "" }
        if ($c1 -ge 8 -or $c2 -ge 8) { & $Logger "ERROR sync->$tag ($dest) rc=$c1/$c2$lv" }
        else { & $Logger "OK sync->$tag ($dest) rc=$c1/$c2$lv" }
    }
}
