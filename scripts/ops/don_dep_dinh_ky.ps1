<#
.SYNOPSIS  Periodic cleanup (owner rules 03/11/2026, extended 08/11/2026). DRY RUN unless -Apply. Keep this file ASCII-only.
           Owner rule 08/11: when in doubt KEEP (listed as kept_uncertain in the report).
           current / previous version: current = %LOCALAPPDATA%\Programs\DemandForecast\current.txt (read only);
           previous = the newest EXISTING version folder older than it (a version only in install-history.json is ignored).
           Groups and rules (everything not listed as a candidate stays):
             backups  <project>\backups: keep the newest backup overall, every backup of the last 7 days (name time),
                      for the current and the previous version the newest *-pre-<version without dots>.zip (pre-1.4.6 ->
                      backup-...-pre-146.zip), the newest backup taken before each install of that version and every
                      backup taken within 20 min before it (install time = version folder creation time, remembered in
                      <project>\logs\don_dep\install-history.json once seen); a kept zip keeps its .sha256 / config-*
                      companions. The other backup zips (+ their companions) are candidates. current.txt unreadable ->
                      group skipped.
             exports  <data>\exports\du_bao\YYYYMMDD\ folders that are not among the 30 newest day folders and older
                      than 30 days (folder date); in the kept folders, *_bo files (earlier versions of the day,
                      du_bao_YYYYMMDD_vK_bo.xlsx) older than 3 days (folder date and last write) while a newer
                      du_bao_YYYYMMDD_vM.xlsx (M > K) exists; otherwise kept (kept_uncertain). <data> = data_dir of
                      %LOCALAPPDATA%\DemandForecast\storage.json (read only); unreadable -> group skipped.
             logs     <data> log folder and <project>\logs\** files older than 30 days: added to
                      logs-archive-YYYYMM.zip next to them (verified) BEFORE deletion; a file in use is never touched.
             tmp      -TmpRoot entries older than -TmpMinAgeHours (default 24; newest creation /
                      last write time of the entry and, for a folder, of everything in it) that no running process names on
                      its command line and that hold no database file in use; names in -TmpKeep are never candidates.
                      1.4.19: no fixed default folder. -TmpRoot, else env DF_OPS_TMP, else key "tmp" of
                      <project>\scripts\ops\ops_config.json (DF_OPS_CONFIG = another file, as scripts\ops\ops_config.py);
                      the env / config value must be a full path (drive or \\server). None of them (or a config file that
                      cannot be read, is not a JSON object, or a "tmp" that is not a non-empty string: one warning) -> no
                      tmp folder: in the default run the group is skipped ("tmp group skipped: ..."), the run goes on;
                      -Groups naming tmp or -TmpKeep without a tmp folder -> exit 2, nothing done. Never guessed (no
                      <parent of project>\tmp). Report tmp_root_source = explicit | env | config | none. A UNC share
                      root (\\server\share) is refused like a drive root, a path that is not valid -> exit 2.
             deploy_temp  %TEMP%\DemandForecast-deploy-* folders older than 1 day (same age rule as tmp) that no
                      running process names on its command line (the managed %TEMP%\DemandForecast-deploy\ is not touched).
             reports  <project>\reports\<folder> with a package* subfolder: data files (.parquet, .csv, .zip,
                      order_lines*) outside the package folder(s). Folders listed in scripts\ops\don_dep_ket_luan.txt
                      (concluded experiments) also: intermediate data files (.parquet .pkl .npz .npy .log .tmp .feather)
                      anywhere below and superseded versions (stem ending _v<N> while the same stem with a higher plain
                      _v<M> and the same extension exists in the same folder); code / text (.py .ps1 .sql .ipynb .sh .R
                      .bat .md .json .txt .yaml .yml) is always kept; lettered variants (_v3b) and matches inside a
                      package* folder are kept (kept_uncertain). Folders in scripts\ops\don_dep_giu.txt are excluded
                      entirely (the keep list wins). -KeepListFile / -ConcludedListFile replace the two lists.
             installs %LOCALAPPDATA%\Programs\DemandForecast\<x.y.z> folders other than the current and the previous
                      version; a folder newer than the current version, not named x.y.z or named in a scheduled task
                      action is kept (kept_uncertain); a
                      folder named on a running process command line / executable path is kept; current.txt is never
                      touched; current.txt unreadable -> group skipped.
             dist_versions  <project>\dist and <project>\worktrees\*\dist: DemandForecast-<x.y.z>* entries (packages,
                      .sha256, manifests, staging folders) of versions older than the current one other than the
                      previous and -DistKeep (newer -> kept_uncertain); deleted with -Apply alone (no -IncludeDist
                      needed: behaviour change 08/11). current.txt unreadable -> group skipped.
             dist     plan of scripts\prune-artifacts.ps1 (dry run); deleted only with -Apply -IncludeDist -DistKeep
                      <rollback version(s)> (-IncludeDist without -DistKeep is refused: no -Keep = rollback package gone);
                      the current and the previous version are added to its -Keep. Not in the totals (dist_versions
                      covers dist\; its deletions are). prune-artifacts.ps1 is not run at all (plan or apply) while
                      anything under dist\ / release\ is a junction / symlink or unreadable (it recurses through junctions).
             claude_temp  (owner 08/11; ONLY when named in -Groups, never in the default run / weekly task)
                      -ClaudeTempRoot (default %TEMP%\claude, long path; leaf name must be "claude"): session folders
                      <root>\<project>\<GUID> taken as finished when ALL hold: not in -ClaudeKeep (session ids, a prefix
                      of >= 8 characters allowed); newest creation / last write time of everything inside older than
                      -ClaudeMinAgeHours (default 24); the session transcript(s) -ClaudeProjectsRoot (default
                      %USERPROFILE%\.claude\projects)\<any project>\<id>.jsonl and \<id>\** (when they exist) also older
                      than that (a running session started with --resume names no id / path on its command line); no
                      running process naming the folder (long, 8.3 or Git Bash form) or the session id; no database
                      file in use (all checked again right before the deletion). Nothing else under the root (project
                      folders themselves, bash-edit-diff, files) is ever selected. Root missing -> skipped.
           -TmpKeep / -ClaudeKeep entries that match no entry / no session folder -> exit 2, nothing done (typo guard).
           -Groups <names> (comma list allowed) runs only these groups: backups, exports, logs, tmp, deploy_temp,
           reports, installs, dist_versions, dist, claude_temp; default = every group except claude_temp; an unknown
           name -> exit 2, nothing done.
           Master keep list (owner 18/11/2026): -KeepListMaster (default <project>\docs\quy-tac\keep_list.txt), one path or
           wildcard pattern (* ?) per line, relative = from <project>; "#" line = comment, " #" starts an end-of-line
           comment (reason + date). 1.4.19: the line "keep_list_format:2" (not an entry; once; format 1 or 2) allows a
           path that starts with %LOCALAPPDATA%\ or %USERPROFILE%\ on the lines after it (process environment of the
           run; value must be a full path with a drive, without * ?); '%' before that line, another variable name, a
           variable that is empty or not expanded -> a line that cannot be read (fail-closed). A cleaner older than
           1.4.19 rejects the format line (':' inside the path) and so also fails closed. Checked right before EVERY
           deletion of every group (and before prune-artifacts.ps1 -Apply): a candidate that equals, lies inside or
           contains (is a parent folder of) a kept path, or that (or one of its parent folders) matches a pattern, is
           never deleted: "KEEP_LIST" line (path, matched entry, line of the list), the run goes on with the other
           entries; a kept backup zip keeps its companions. Paths compared
           case-insensitive, / = \, . and .. resolved, 8.3 names expanded, junction / symlink targets resolved. List
           missing, empty (no entry) or with a line that cannot be read -> fail-closed: nothing deleted (every candidate
           counts as blocked), exit 1, with -Apply ONE notice through scripts\ops\runner\notify.py. Every run prints the
           table "MUC BI KEEP_LIST CHAN" (blocked count next to the candidate count).
           Plan lock (1.4.15, owner 19/11/2026): every run prints and records PLAN_HASH (report plan_hash; the hashed text
           is written to don_dep-<stamp>.plan.txt) and KEEP_LIST_SHA256 (report keep_list.sha256 = SHA-256 of the bytes
           of the keep list that were parsed; empty when it cannot be read). PLAN_HASH = SHA-256 (lower-case hex) of a
           canonical text (UTF-8 without BOM, LF, final LF): v=1, groups, include_dist, dist_keep, tmp_keep, claude_keep,
           tmp_min_age_hours, claude_min_age_hours, project_root, tmp_root, keep_list, one "group|<name>|<status>" line
           per group, then sorted (ordinal, lower case) "C|<group>|<kind>|<path>" lines for every candidate (logs:
           "|<archive zip>" appended; dist: the prune-artifacts.ps1 plan) and "B|<group>|<path>|<entry>" lines for every
           entry blocked by the keep list; no size and no time. -Apply needs -PlanHash and -KeepListHash (64 hex digits,
           any case) equal to the values computed again by this run, after every group is computed and before anything
           is archived or deleted; missing, malformed or different -> exit 2, nothing deleted, report mode APPLY_REFUSED
           ("keep_list changed after the plan" / "plan changed"). A keep list that is not usable keeps the fail-closed
           behaviour above (exit 1, notice) and nothing is applied. With -Apply, -KeepListMaster must be empty or resolve
           to <project>\docs\quy-tac\keep_list.txt (else exit 2, nothing done). Right before deleting a folder
           candidate: anything in it (or the folder itself) written at or after the start of the run -> not deleted
           ("changed after the plan"). dist with -Apply -IncludeDist: prune-artifacts.ps1 -Apply runs only when its dry run
           (same -Keep) lists exactly the planned dist candidates that still exist (dist_versions may have deleted some);
           else, or when its output cannot be read, it is not run (error, exit 1); a dist\ / release\ entry that disappears
           while it runs and is not planned -> error, exit 1.
           Keep list "contains kept (pattern)": a candidate folder that holds, at any depth, an entry matching a pattern
           of the list is blocked (reason "contains kept (pattern) <path>"); the tree below is walked (junctions /
           symlinks not entered) up to $KeepTreeMax entries; more entries or a folder that cannot be listed -> blocked
           ("fail-closed"). Pattern prefixes: a backtick in a folder name is escaped too (S1). Keep list notice with
           -Apply: keep_list.notice_status = sent | failed | not_applicable; notified = true only when notify.py exits
           0; failed -> the next -Apply run sends it again.
           S-a (22/11): a keep list check that throws deletes nothing for that entry (error, exit 1); an unexpected
           error stops every further deletion (apply_stopped), reports still written, exit 1.
           Companions: a .sha256 / config-* companion of a backup zip (companion_of) is deleted only when that zip is
           gone right before (else "main zip not deleted: companion kept"); the plan lists them per zip ("TEP DI KEM /
           companions", report companions / companions_kept).
           Items log (1.4.15, -Apply only): logs\don_dep\don_dep-<stamp>.items.jsonl, one JSON line appended per event
           (start, intent "deleting" BEFORE each deletion, result deleted | not_deleted | blocked | skipped | error |
           archived, prune_start / prune_end, end); log not writable at the start -> nothing deleted, exit 1; intent line
           not written -> that entry not deleted (error).
           Info only: <project>\worktrees\<name> git worktrees whose version is installed, whose HEAD is on a
           remote-tracking branch, whose tag v<version> exists and whose status is clean -> "worktree_can_remove"
           (never removed here: scripts\ops\archive_worktree.py).
           Never: follows or deletes through a junction / symlink: a group root or a candidate that is, or lies under,
           a reparse point (any parent up to the drive root) is reported and skipped; touches the live DB, models,
           %LOCALAPPDATA%\DemandForecast, %LOCALAPPDATA%\Programs\DemandForecast (except a version folder of the
           installs group), checkpoints\, dist\ (except the dist_versions group and prune-artifacts.ps1 with
           -IncludeDist). Refuses a ProjectRoot inside %LOCALAPPDATA%\Programs\DemandForecast
           or %LOCALAPPDATA%\DemandForecast (a packaged copy: pass -ProjectRoot <source folder>; 8.3 short names are
           expanded first) or holding VERSION with current.txt next to it; a -TmpRoot that is a drive root or the
           project / data / %LOCALAPPDATA% folder or one of their parents.
           Report: <project>\logs\don_dep\don_dep-YYYYMMDD-HHMMSS.json (+ .txt): per group candidates (count, bytes),
           kept_uncertain, before / after; totals. With -Apply the .txt lists every candidate: "deleted <group> <GB>
           <path>" or "NOT deleted <group> <path> - <reason>". Exit 0 ok, 1 error, 2 refused.
           The weekly task should run scripts\ops\don_dep_current.ps1 (runs the script of the INSTALLED version).
.EXAMPLE   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\ops\don_dep_dinh_ky.ps1            (plan only)
           ... -Apply -PlanHash <PLAN_HASH> -KeepListHash <KEEP_LIST_SHA256>   (delete; the hashes of the approved plan)
           ... -IncludeDist -DistKeep 1.3.1 (plan), then the same + -Apply -PlanHash .. -KeepListHash ..  (also dist\)
           ... -Groups tmp,claude_temp -TmpKeep src148 -ClaudeKeep 145cefda,85d15b29          (plan of these 2 groups)
           ... the same arguments + -Apply -PlanHash <..> -KeepListHash <..>                  (delete in these 2 only)
#>
param([string]$ProjectRoot = "", [switch]$Apply, [switch]$IncludeDist, [string[]]$DistKeep = @(),
      [string]$KeepListFile = "", [string]$ConcludedListFile = "",   # reports lists (default: next to this script)
      [string]$TmpRoot = "",                    # 1.4.19: else DF_OPS_TMP, else ops_config.json "tmp", else none (tests pass their own)
      [string[]]$Groups = @(),                  # default: every group except claude_temp
      [int]$TmpMinAgeHours = 24, [string[]]$TmpKeep = @(),
      [string]$ClaudeTempRoot = "",             # default %TEMP%\claude (tests pass their own)
      [string[]]$ClaudeKeep = @(), [int]$ClaudeMinAgeHours = 24,
      [string]$ClaudeProjectsRoot = "",         # session transcripts, default %USERPROFILE%\.claude\projects (read only)
      [string]$KeepListMaster = "",             # master keep list, default <project>\docs\quy-tac\keep_list.txt (read only)
      [string]$PlanHash = "", [string]$KeepListHash = "")   # -Apply: PLAN_HASH / KEEP_LIST_SHA256 of the approved dry run
$ErrorActionPreference = "Stop"
$Now = Get-Date
$Today = $Now.Date
$Inv = [Globalization.CultureInfo]::InvariantCulture

# -DistKeep "1.3.1,1.2.14" (one string through -File / the scheduled task) or an array
$DistKeep = @($DistKeep | ForEach-Object { "$_".Split(',') } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
foreach ($v in $DistKeep) {
    if ($v -notmatch '^\d+\.\d+\.\d+$') { Write-Host "-DistKeep: not a version x.y.z: $v. Nothing done." -ForegroundColor Red; exit 2 }
}
if ($IncludeDist -and $DistKeep.Count -eq 0) {
    Write-Host "-IncludeDist needs -DistKeep <rollback version> (without it prune-artifacts.ps1 deletes the rollback package). Nothing done." -ForegroundColor Red
    exit 2
}
# -Groups / -TmpKeep / -ClaudeKeep: "a,b" (one string through -File) or an array, like -DistKeep
$AllGroups = @("backups", "exports", "logs", "tmp", "deploy_temp", "reports", "installs", "dist_versions", "dist", "claude_temp")
$Groups = @($Groups | ForEach-Object { "$_".Split(',') } | ForEach-Object { $_.Trim().ToLowerInvariant() } | Where-Object { $_ } | Sort-Object -Unique)
foreach ($n in $Groups) {
    if ($AllGroups -notcontains $n) { Write-Host "-Groups: unknown group $n (valid: $($AllGroups -join ', ')). Nothing done." -ForegroundColor Red; exit 2 }
}
# default run (weekly task): every group except claude_temp, which runs only when named
$Selected = if ($Groups.Count) { @($AllGroups | Where-Object { $Groups -contains $_ }) } else { @($AllGroups | Where-Object { $_ -ne "claude_temp" }) }
$TmpKeep = @($TmpKeep | ForEach-Object { "$_".Split(',') } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
foreach ($n in $TmpKeep) {
    if ($n.IndexOfAny([char[]]@('\', '/', ':')) -ge 0 -or $n -eq "." -or $n -eq "..") {
        Write-Host "-TmpKeep: an entry name directly under -TmpRoot expected, not a path: $n. Nothing done." -ForegroundColor Red; exit 2
    }
}
$ClaudeKeep = @($ClaudeKeep | ForEach-Object { "$_".Split(',') } | ForEach-Object { $_.Trim().ToLowerInvariant() } | Where-Object { $_ })
foreach ($n in $ClaudeKeep) {
    if ($n -notmatch '^[0-9a-f][0-9a-f-]{7,35}$') { Write-Host "-ClaudeKeep: a session id (or a prefix of >= 8 characters) expected: $n. Nothing done." -ForegroundColor Red; exit 2 }
}
foreach ($h in @(@("-TmpMinAgeHours", $TmpMinAgeHours), @("-ClaudeMinAgeHours", $ClaudeMinAgeHours))) {
    if ($h[1] -lt 1) { Write-Host "$($h[0]) must be at least 1 (hours): $($h[1]). Nothing done." -ForegroundColor Red; exit 2 }
}
Add-Type -Namespace DfCleanup -Name Native -MemberDefinition @'
[DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
public static extern uint GetLongPathName(string shortPath, System.Text.StringBuilder longPath, uint bufferLength);
[DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
public static extern uint GetShortPathName(string longPath, System.Text.StringBuilder shortPath, uint bufferLength);
'@

function Get-LongPath([string]$Path) {
    # full path with 8.3 short names (C:\Users\USERNA~1\...) expanded, so that every prefix check compares one form;
    # a part that does not exist (yet) is kept as given
    $p = [IO.Path]::GetFullPath($Path)
    if ($p.Length -gt 3) { $p = $p.TrimEnd('\') }
    $rest = ""
    while ($p) {
        $sb = New-Object System.Text.StringBuilder 32768
        $n = [DfCleanup.Native]::GetLongPathName($p, $sb, [uint32]$sb.Capacity)
        if ($n -gt 0 -and $n -lt $sb.Capacity) {
            $l = $sb.ToString()
            if ($l.Length -gt 3) { $l = $l.TrimEnd('\') }
            if ($rest) { return [IO.Path]::Combine($l, $rest) }
            return $l
        }
        $leaf = [IO.Path]::GetFileName($p)
        $rest = if ($rest) { [IO.Path]::Combine($leaf, $rest) } else { $leaf }
        $p = [IO.Path]::GetDirectoryName($p)
    }
    return [IO.Path]::GetFullPath($Path).TrimEnd('\')
}

function Test-Under([string]$Path, [string]$Base) {
    # $Path equals $Base or lies under it (both long full paths, case-insensitive)
    return ($Path.TrimEnd('\') + '\').StartsWith($Base.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)
}

$LocalApp = Get-LongPath (Join-Path $env:LOCALAPPDATA "DemandForecast")
$ProgDir = Get-LongPath (Join-Path $env:LOCALAPPDATA "Programs\DemandForecast")

if (-not $ProjectRoot) { $ProjectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
if (-not (Test-Path -LiteralPath (Join-Path $ProjectRoot "scripts") -PathType Container)) {
    Write-Host "ProjectRoot is not a Demand Forecasting folder (no scripts\): $ProjectRoot" -ForegroundColor Red
    exit 1
}
$ProjectRoot = Get-LongPath (Resolve-Path -LiteralPath $ProjectRoot).Path
foreach ($base in @($ProgDir, $LocalApp)) {
    # a packaged copy (<installed version>\scripts\ops) would otherwise clean the installation folder
    if (Test-Under $ProjectRoot $base) {
        Write-Host "ProjectRoot is inside $base ($ProjectRoot): pass -ProjectRoot <source folder>. Nothing done." -ForegroundColor Red
        exit 2
    }
}
if ((Test-Path -LiteralPath (Join-Path $ProjectRoot "VERSION") -PathType Leaf) -and
    (Test-Path -LiteralPath (Join-Path (Split-Path -Parent $ProjectRoot) "current.txt") -PathType Leaf)) {
    # an installed version folder elsewhere (VERSION + current.txt next to it), e.g. another %LOCALAPPDATA%
    Write-Host "ProjectRoot is an installed version folder ($ProjectRoot): pass -ProjectRoot <source folder>. Nothing done." -ForegroundColor Red
    exit 2
}

function Read-OpsConfigTmp {
    # key "tmp" of scripts\ops\ops_config.json (DF_OPS_CONFIG = another file, like ops_config.py), READ ONLY:
    # @{ value; warn }; a file that cannot be used gives no value and one warning (never a guess)
    $f = if ($env:DF_OPS_CONFIG) { $env:DF_OPS_CONFIG } else { Join-Path $ProjectRoot "scripts\ops\ops_config.json" }
    if (-not [IO.Path]::IsPathRooted($f)) { $f = Join-Path (Get-Location -PSProvider FileSystem).Path $f }
    if (-not (Test-Path -LiteralPath $f -PathType Leaf)) {
        # the default file is optional; a DF_OPS_CONFIG that names no file is worth one line
        return @{ value = ""; warn = $(if ($env:DF_OPS_CONFIG) { "DF_OPS_CONFIG names no file ($f): no tmp folder from it" } else { "" }) }
    }
    try { $cfg = [IO.File]::ReadAllText($f, [Text.Encoding]::UTF8) | ConvertFrom-Json }     # a UTF-8 BOM is dropped
    catch { return @{ value = ""; warn = "ops_config.json unreadable ($f): $($_.Exception.GetType().Name)" } }
    if ($cfg -isnot [Management.Automation.PSCustomObject]) { return @{ value = ""; warn = "ops_config.json is not a JSON object ($f)" } }
    $p = @($cfg.PSObject.Properties | Where-Object { $_.Name -ceq "tmp" })
    if (-not $p.Count) {
        $q = @($cfg.PSObject.Properties | Where-Object { $_.Name -ieq "tmp" })      # "TMP" / "Tmp": ignored, as ops_config.py
        return @{ value = ""; warn = $(if ($q.Count) { "ops_config.json key `"$($q[0].Name)`": key must be lower case 'tmp' (ignored) ($f)" } else { "" }) }
    }
    if ($p[0].Value -isnot [string] -or -not $p[0].Value.Trim()) { return @{ value = ""; warn = "ops_config.json `"tmp`" is not a non-empty string ($f)" } }
    return @{ value = $p[0].Value.Trim(); warn = "" }
}

# -TmpRoot (1.4.19): no fixed default folder. By priority -TmpRoot, env DF_OPS_TMP, "tmp" of ops_config.json; none ->
# no tmp folder (fail-closed: the tmp group selects nothing; never <parent of project>\tmp, it could be a shared C:\tmp)
$TmpRoot = "$TmpRoot".Trim()
$TmpRootSource = "none"
$TmpRootWarn = ""
$fullRe = '^([A-Za-z]:\\|\\\\[^\\?.])'                      # env / config: a full path (drive or \\server), nothing relative
if ($TmpRoot) { $TmpRootSource = "explicit" }
elseif ("$env:DF_OPS_TMP".Trim()) {
    $v = "$env:DF_OPS_TMP".Trim()
    if ($v -match $fullRe) { $TmpRoot = $v; $TmpRootSource = "env" }
    else { $TmpRootWarn = "DF_OPS_TMP is not a full path ($v): ignored" }
} else {
    $oc = Read-OpsConfigTmp
    $TmpRootWarn = $oc.warn
    if ($oc.value -and $oc.value -match $fullRe) { $TmpRoot = $oc.value; $TmpRootSource = "config" }
    elseif ($oc.value) { $TmpRootWarn = "ops_config.json `"tmp`" is not a full path ($($oc.value)): ignored" }
}
if ($TmpRootWarn) { Write-Host "WARNING: $TmpRootWarn" -ForegroundColor Yellow }
$TmpSkipNote = "tmp group skipped: no -TmpRoot / DF_OPS_TMP / ops_config.json tmp"
if ($TmpRoot) {
    # a character a path cannot hold (C:\a|b, C:\a:b) must refuse the run, not stop it with a raw .NET exception
    try { $TmpRoot = Get-LongPath $TmpRoot }
    catch { Write-Host "-TmpRoot $TmpRoot ($TmpRootSource) is not a valid path: refused. Nothing done." -ForegroundColor Red; exit 2 }
}
elseif ($Groups -contains "tmp" -or $TmpKeep.Count) {
    # the tmp group asked for by name (or -TmpKeep given) but no folder known: refuse instead of a silent no-op
    Write-Host "-Groups tmp / -TmpKeep without a tmp folder: pass -TmpRoot, set DF_OPS_TMP or `"tmp`" in scripts\ops\ops_config.json. Nothing done." -ForegroundColor Red
    exit 2
} elseif ($Selected -contains "tmp") { Write-Host $TmpSkipNote -ForegroundColor Yellow }
$HistFile = Join-Path $ProjectRoot "logs\don_dep\install-history.json"
$Script:InstallHistory = $null

function Test-Reparse($Item) { return [bool]($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) }

function Get-ReparseInChain([string]$Path) {
    # the path itself or the first parent (up to the drive root) that is a junction / symlink, else $null;
    # GetAttributes reads the link itself (never its target); a part that cannot be read counts as one
    $p = [IO.Path]::GetFullPath($Path)
    if ($p.Length -gt 3) { $p = $p.TrimEnd('\') }
    while ($p) {
        try {
            if ([IO.File]::GetAttributes($p) -band [IO.FileAttributes]::ReparsePoint) { return $p }
        } catch [IO.FileNotFoundException], [IO.DirectoryNotFoundException] {
        } catch { return "$p (attributes unreadable)" }
        $p = [IO.Path]::GetDirectoryName($p)
    }
    return $null
}

function Get-Tree([string]$Dir) {
    # files and folders under $Dir; a reparse point (junction / symlink) is reported, never entered
    $res = [pscustomobject]@{ files = New-Object System.Collections.Generic.List[object]
                              dirs = New-Object System.Collections.Generic.List[object]
                              reparse = New-Object System.Collections.Generic.List[string]
                              errors = New-Object System.Collections.Generic.List[string] }
    $stack = New-Object System.Collections.Generic.Stack[string]
    $stack.Push($Dir)
    while ($stack.Count -gt 0) {
        $d = $stack.Pop()
        try { $items = @(Get-ChildItem -LiteralPath $d -Force -ErrorAction Stop) }
        catch { $res.errors.Add("${d}: $($_.Exception.Message)"); continue }
        foreach ($i in $items) {
            if (Test-Reparse $i) { $res.reparse.Add($i.FullName); continue }
            if ($i.PSIsContainer) { $res.dirs.Add($i); $stack.Push($i.FullName) } else { $res.files.Add($i) }
        }
    }
    return $res
}

function Get-Sum($Files) { $t = 0L; foreach ($f in $Files) { $t += $f.Length }; return $t }

function Test-InUse([string]$Path) {
    # an exclusive read open fails while another process (e.g. the app logger) has the file open
    try { $s = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::None); $s.Close(); return $false }
    catch { return $true }
}

function Read-StorageConfig {
    # data_dir / logs_dir of storage.json, READ ONLY (never written by this script)
    $f = Join-Path $LocalApp "storage.json"
    if (-not (Test-Path -LiteralPath $f -PathType Leaf)) { return @{ ok = $false; note = "storage.json not found: data folder unknown" } }
    try { $cfg = Get-Content -LiteralPath $f -Raw -Encoding UTF8 | ConvertFrom-Json }
    catch { return @{ ok = $false; note = "storage.json unreadable: $($_.Exception.GetType().Name)" } }
    $d = "$($cfg.data_dir)"
    if (-not $d -or -not [IO.Path]::IsPathRooted($d) -or -not (Test-Path -LiteralPath $d -PathType Container)) {
        return @{ ok = $false; note = "storage.json has no usable data_dir" }
    }
    $l = "$($cfg.logs_dir)"
    if (-not $l -or -not [IO.Path]::IsPathRooted($l)) { $l = Join-Path $d "logs" }
    return @{ ok = $true; data = (Get-LongPath $d); logs = (Get-LongPath $l); note = "" }
}

$Storage = Read-StorageConfig
$DataDir = if ($Storage.ok) { $Storage.data } else { $null }

function Read-InstallState {
    # current version = current.txt (READ ONLY); previous = newest EXISTING version folder x.y.z older than it (a version
    # only remembered in install-history.json whose folder is gone is not a rollback target); versions = folders + history
    $st = @{ ok = $false; current = $null; previous = $null; keep = @(); versions = @(); note = "" }
    $f = Join-Path $ProgDir "current.txt"
    if (-not (Test-Path -LiteralPath $ProgDir -PathType Container)) { $st.note = "install folder not found"; return $st }
    if (-not (Test-Path -LiteralPath $f -PathType Leaf)) { $st.note = "current.txt not found"; return $st }
    try { $v = "$(Get-Content -LiteralPath $f -Raw -ErrorAction Stop)".Trim() } catch { $st.note = "current.txt unreadable"; return $st }
    if ($v -notmatch '^\d+\.\d+\.\d+$') { $st.note = "current.txt holds no version x.y.z"; return $st }
    $vs = @{}
    $dirs = @()
    foreach ($d in @(Get-ChildItem -LiteralPath $ProgDir -Directory -Force)) {
        if ($d.Name -match '^\d+\.\d+\.\d+$') { $vs[$d.Name] = $true; if (-not (Test-Reparse $d)) { $dirs += $d.Name } }
    }
    if (Test-Path -LiteralPath $HistFile -PathType Leaf) {
        try {
            foreach ($e in @((Get-Content -LiteralPath $HistFile -Raw -Encoding UTF8 | ConvertFrom-Json).installs)) {
                if ("$($e.version)" -match '^\d+\.\d+\.\d+$') { $vs["$($e.version)"] = $true }
            }
        } catch { $st.note = "install-history.json unreadable; " }
    }
    $older = @($dirs | Where-Object { [version]$_ -lt [version]$v } | Sort-Object { [version]$_ })
    $st.ok = $true
    $st.current = $v
    $st.versions = @($vs.Keys)
    if ($older.Count) { $st.previous = $older[$older.Count - 1] }
    $st.keep = @(@($v, $st.previous) | Where-Object { $_ })
    $st.note += "current $v, previous $(if ($st.previous) { $st.previous } else { 'none' })"
    return $st
}

$Inst = Read-InstallState
$Script:ProcLines = $null

function Get-ProcLines {
    # command line + executable path of every running process (lower case, / -> \), read once; $null = unreadable
    if ($null -ne $Script:ProcLines) { return , $Script:ProcLines }
    try {
        $Script:ProcLines = @(Get-CimInstance Win32_Process -ErrorAction Stop | ForEach-Object {
            [pscustomobject]@{ pid = $_.ProcessId; text = ("$($_.CommandLine) | $($_.ExecutablePath)").ToLowerInvariant().Replace('/', '\') } })
    } catch { return $null }
    return , $Script:ProcLines
}

function Get-PathUsers([string]$Path) {
    # pids whose command line / executable path names $Path (long or 8.3 short form, Git Bash form) or something below
    # it; nothing when the process list is unreadable (callers check Get-ProcLines first)
    $procs = Get-ProcLines
    if ($null -eq $procs) { return $null }
    $forms = @($Path.ToLowerInvariant())
    $sb = New-Object System.Text.StringBuilder 32768
    $n = [DfCleanup.Native]::GetShortPathName($Path, $sb, [uint32]$sb.Capacity)
    if ($n -gt 0 -and $n -lt $sb.Capacity) { $forms += $sb.ToString().ToLowerInvariant() }
    if ($Path -match '^([A-Za-z]):\\(.*)$') { $forms += ("\" + $Matches[1] + "\" + $Matches[2]).ToLowerInvariant() }
    $pats = @($forms | Sort-Object -Unique | ForEach-Object { [regex]::Escape($_.TrimEnd('\')) + '(\\|"|''|\s|\||$)' })
    return @($procs | Where-Object { $t = $_.text; @($pats | Where-Object { [regex]::IsMatch($t, $_) }).Count -gt 0 } | ForEach-Object { $_.pid })
}

# -TmpRoot: never a drive root, never the project / data / %LOCALAPPDATA% folders or one of their parents
# (whatever its source; no tmp folder: nothing to check, the group is skipped); a UNC share root (\\server\share, e.g.
# \\localhost\c$ = a whole drive) counts as a drive root, a folder inside a share (\\server\share\tmp) is allowed
$tmpBad = $null
if ($TmpRoot -and ($TmpRoot.Length -le 3 -or $TmpRoot -match '^\\\\[^\\]+\\[^\\]+\\?$')) { $tmpBad = "a drive root / UNC share root" }
foreach ($x in @($ProjectRoot, $DataDir, $LocalApp, $ProgDir)) {
    if ($TmpRoot -and -not $tmpBad -and $x -and (Test-Under $x $TmpRoot)) { $tmpBad = "$x or one of its parents" }
}
if ($tmpBad) {
    Write-Host "-TmpRoot $TmpRoot ($TmpRootSource) is ${tmpBad}: refused. Nothing done." -ForegroundColor Red
    exit 2
}
# -ClaudeTempRoot (claude_temp group): same refusals as -TmpRoot; checked only when the group is selected
$ClaudeRoot = $null
if ($ClaudeTempRoot) { $ClaudeRoot = Get-LongPath $ClaudeTempRoot }
elseif ($env:TEMP -and [IO.Path]::IsPathRooted($env:TEMP)) { $ClaudeRoot = Get-LongPath (Join-Path $env:TEMP "claude") }
if ($ClaudeRoot -and $Selected -contains "claude_temp") {
    $cBad = $null
    if ($ClaudeRoot.Length -le 3) { $cBad = "a drive root" }
    foreach ($x in @($ProjectRoot, $DataDir, $LocalApp, $ProgDir)) {
        if (-not $cBad -and $x -and (Test-Under $x $ClaudeRoot)) { $cBad = "$x or one of its parents" }
    }
    if (-not $cBad -and (Split-Path $ClaudeRoot -Leaf) -ine "claude") { $cBad = "not a folder named claude" }
    if ($cBad) {
        Write-Host "-ClaudeTempRoot $ClaudeRoot is ${cBad}: refused. Nothing done." -ForegroundColor Red
        exit 2
    }
}
$ProjRootClaude = $null
if ($ClaudeProjectsRoot) { $ProjRootClaude = Get-LongPath $ClaudeProjectsRoot }
elseif ($env:USERPROFILE -and [IO.Path]::IsPathRooted($env:USERPROFILE)) { $ProjRootClaude = Get-LongPath (Join-Path $env:USERPROFILE ".claude\projects") }

# typo guard (owner 08/11, g1 copy): a -TmpKeep / -ClaudeKeep entry that matches nothing refuses the whole run
if ($TmpRoot -and $Selected -contains "tmp") {
    foreach ($n in $TmpKeep) {
        if (-not (Test-Path -LiteralPath (Join-Path $TmpRoot $n))) {
            Write-Host "-TmpKeep: no entry $n under $TmpRoot (typo?). Nothing done." -ForegroundColor Red; exit 2
        }
    }
}
if ($Selected -contains "claude_temp" -and $ClaudeKeep.Count) {
    $sids = @()
    if ($ClaudeRoot -and (Test-Path -LiteralPath $ClaudeRoot -PathType Container)) {
        foreach ($p in @(Get-ChildItem -LiteralPath $ClaudeRoot -Directory -Force | Where-Object { -not (Test-Reparse $_) })) {
            $sids += @(Get-ChildItem -LiteralPath $p.FullName -Directory -Force | ForEach-Object { $_.Name.ToLowerInvariant() })
        }
    }
    foreach ($n in $ClaudeKeep) {
        if (@($sids | Where-Object { $_ -match '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' -and $_.StartsWith($n) }).Count -eq 0) {
            Write-Host "-ClaudeKeep: no session folder $n* under $ClaudeRoot\<project> (typo?). Nothing done." -ForegroundColor Red; exit 2
        }
    }
}

# ------------------------------------------------------------------ master keep list (owner 18/11/2026)
# the keep notes of 11/11 lived only in reports and logs, and kept backups were deleted: this list is checked in code
# right before every deletion (Add-Candidate, Remove-Candidate, prune-artifacts.ps1 -Apply)
$KeepListDefault = Join-Path $ProjectRoot "docs\quy-tac\keep_list.txt"
$KeepListGiven = $KeepListMaster
if (-not $KeepListMaster) { $KeepListMaster = $KeepListDefault }

function Get-Sha256Hex([byte[]]$Bytes) {
    # lower-case hex SHA-256
    $h = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($h.ComputeHash($Bytes)).Replace("-", "")).ToLowerInvariant() } finally { $h.Dispose() }
}

function Get-RealPath([string]$Path) {
    # $Path with each existing junction / symlink in it replaced by its target (keep list compare only); a part that
    # does not exist or cannot be read is kept as given
    $p = $Path
    for ($n = 0; $n -lt 16; $n++) {
        $rp = Get-ReparseInChain $p
        if (-not $rp -or $rp.EndsWith("(attributes unreadable)")) { break }
        try {
            $tg = "$(@((Get-Item -LiteralPath $rp -Force -ErrorAction Stop).Target) | Where-Object { $_ } | Select-Object -First 1)"
            if (-not $tg) { break }
            if ($tg.StartsWith('\??\')) { $tg = $tg.Substring(4) }
            if (-not [IO.Path]::IsPathRooted($tg)) { $tg = [IO.Path]::Combine((Split-Path -Parent $rp), $tg) }
            $q = (Get-LongPath $tg) + $p.Substring($rp.Length)
        } catch { break }
        if ($q -ieq $p) { break }
        $p = $q
    }
    return $p
}

function Get-KeepForms([string]$Path) {
    # forms of a full path that are compared: long path (8.3 expanded, . and .. resolved) and its real path
    $l = Get-LongPath $Path
    $r = Get-RealPath $l
    if ($r -ieq $l) { return @($l) }
    return @($l, $r)
}

$Script:EscapeKeepsBacktick = ([Management.Automation.WildcardPattern]::Escape('`') -eq '`')

function Read-KeepList([string]$File) {
    # .ok = $false (missing, unreadable, a line that cannot be read, no entry) -> fail-closed: every candidate is blocked
    # .sha256 = SHA-256 of the very bytes that are parsed (read once; 1.4.15 plan lock), "" when they cannot be read
    $kl = [ordered]@{ ok = $false; file = $File; entries = @(); error = ""; notified = $false; notify_note = ""; notice_status = "not_applicable"
                      sha256 = "" }
    if (-not (Test-Path -LiteralPath $File -PathType Leaf)) { $kl.error = "keep list not found: $File"; return $kl }
    try {
        $bytes = [IO.File]::ReadAllBytes($File)
        $kl.sha256 = Get-Sha256Hex $bytes
        # decoded like Get-Content -Encoding UTF8 did: a StreamReader (UTF-8, byte order mark detected and dropped),
        # lines split at CR LF / LF / CR, no empty line after a final line break
        $sr = New-Object IO.StreamReader((New-Object IO.MemoryStream(, $bytes)), (New-Object Text.UTF8Encoding $false), $true)
        $raw = @()
        try { while ($null -ne ($ln = $sr.ReadLine())) { $raw += $ln } } finally { $sr.Dispose() }
    } catch { $kl.error = "keep list unreadable: $File ($($_.Exception.Message))"; return $kl }
    $entries = @()
    $no = 0
    # 1.4.19: a line "keep_list_format:2" (not an entry) allows %LOCALAPPDATA% / %USERPROFILE% at the start of a path;
    # an older cleaner rejects that line (':' inside the path) and so fails closed instead of keeping a wrong path
    $format = 0
    foreach ($line in $raw) {
        $no += 1
        $t = "$line".Trim()
        if (-not $t -or $t.StartsWith("#")) { continue }
        $s = ($t -replace '\s#.*$', '').Trim().Replace('/', '\')
        try {
            if (-not $s) { throw "no path before the comment" }
            if ($s -match '^keep_list_format:(\d+)$') {
                if ($format) { throw "second keep_list_format line" }
                $format = [int]$Matches[1]
                if ($format -lt 1 -or $format -gt 2) { throw "keep_list_format $format not supported (1 or 2)" }
                continue
            }
            if ($s.Contains('%')) {
                if ($format -lt 2) { throw "'%' without a keep_list_format:2 line before it" }
                if ($s -match '^%([^%\\]+)%\\') {
                    $name = $Matches[1]
                    if (@('LOCALAPPDATA', 'USERPROFILE') -notcontains $name.ToUpperInvariant()) { throw "variable %$name% not allowed (LOCALAPPDATA, USERPROFILE)" }
                    $v = [Environment]::GetEnvironmentVariable($name)
                    if (-not $v -or -not $v.Trim()) { throw "variable %$name% is empty" }
                    if ($v -notmatch '^[A-Za-z]:\\') { throw "variable %$name% is not a full path with a drive" }
                    if ($v.IndexOfAny([char[]]@('*', '?')) -ge 0) { throw "variable %$name% contains * or ?" }
                    $s = $v.TrimEnd('\') + $s.Substring($name.Length + 2)
                }
                if ($s -match '%[^%\\]+%') { throw "variable not expanded (only %LOCALAPPDATA%\ or %USERPROFILE%\ at the start)" }
            }
            if ($s.IndexOfAny([IO.Path]::GetInvalidPathChars()) -ge 0) { throw "invalid character in path" }
            if ($s -match '^[A-Za-z]:(?!\\)') { throw "drive without \ (drive-relative path)" }
            if ($s.StartsWith('\') -and -not $s.StartsWith('\\')) { throw "path without a drive" }
            if ($s.LastIndexOf(':') -gt 1) { throw "':' inside the path" }
            if (-not [IO.Path]::IsPathRooted($s)) { $s = [IO.Path]::Combine($ProjectRoot, $s) }
            if ($s.IndexOfAny([char[]]@('*', '?')) -lt 0) {
                $entries += [pscustomobject]@{ line = $no; raw = $t; wild = $false; forms = @(Get-KeepForms ([IO.Path]::GetFullPath($s))) }
                continue
            }
            # pattern: the folder before the first wildcard part is normalised; '.' / '..' after a wildcard cannot be
            $segs = $s.TrimEnd('\').Split('\')
            $idx = 0
            while ($segs[$idx].IndexOfAny([char[]]@('*', '?')) -lt 0) { $idx += 1 }
            if ($idx -eq 0) { throw "wildcard in the drive part" }
            $rest = @($segs[$idx..($segs.Count - 1)])
            if (@($rest | Where-Object { $_ -eq "." -or $_ -eq ".." -or $_ -eq "" }).Count) { throw "'.', '..' or '\\' after a wildcard" }
            $pre = $segs[0..($idx - 1)] -join '\'
            if ($pre -match '^[A-Za-z]:$') { $pre += '\' }
            if ($pre.StartsWith('\\') -and $idx -lt 4) { throw "wildcard in the server / share part" }
            $prefixes = @(Get-KeepForms ([IO.Path]::GetFullPath($pre)))
            $tail = ($rest -join '\').Replace('`', '``').Replace('[', '`[').Replace(']', '`]')
            # S1 (1.4.15): WildcardPattern.Escape of PS 5.1 leaves a backtick as it is (a folder name with ` would then
            # never match): the backtick is doubled first, only where Escape does not do it itself (PS 7 does)
            $pats = @($prefixes | ForEach-Object {
                $lit = $_.TrimEnd('\')
                if ($Script:EscapeKeepsBacktick) { $lit = $lit.Replace('`', '``') }
                [Management.Automation.WildcardPattern]::Escape($lit) + '\' + $tail })
            $entries += [pscustomobject]@{ line = $no; raw = $t; wild = $true; prefixes = $prefixes; patterns = $pats }
        } catch {
            $kl.error = "keep list line $no cannot be read ($($_.Exception.Message)): $t"
            return $kl
        }
    }
    if ($entries.Count -eq 0) { $kl.error = "keep list has no entry (only comments / blank lines): $File"; return $kl }
    $kl.entries = $entries
    $kl.ok = $true
    return $kl
}

function Get-PatternLiteral([string]$Pattern) {
    # leading literal text of a -like pattern (escapes removed), up to its first wildcard character
    $sb = New-Object System.Text.StringBuilder
    for ($i = 0; $i -lt $Pattern.Length; $i++) {
        $ch = $Pattern[$i]
        if ($ch -eq '`' -and $i + 1 -lt $Pattern.Length) { $i += 1; [void]$sb.Append($Pattern[$i]); continue }
        if ($ch -eq '*' -or $ch -eq '?' -or $ch -eq '[') { break }
        [void]$sb.Append($ch)
    }
    return $sb.ToString()
}

function Find-PatternInTree([string]$Dir, $Patterns) {
    # first entry below folder $Dir (any depth) that matches one of $Patterns ('*' also crosses '\'), or why the folder
    # could not be checked (fail-closed); $null = nothing below matches or $Dir is not a folder. Junctions / symlinks
    # below $Dir are not followed (their own path is still compared). Only patterns whose literal start is compatible
    # with $Dir are tried (no other entry below $Dir can match), so most folders are never listed
    $d = $Dir.TrimEnd('\') + '\'
    $pats = @(foreach ($p in $Patterns) {
        $l = Get-PatternLiteral $p
        if ($l.StartsWith($d, [StringComparison]::OrdinalIgnoreCase) -or $d.StartsWith($l, [StringComparison]::OrdinalIgnoreCase)) { $p }
    })
    if (-not $pats.Count -or -not (Test-Path -LiteralPath $Dir -PathType Container)) { return $null }
    $n = 0
    try {
        $stack = New-Object System.Collections.Stack
        $stack.Push((New-Object IO.DirectoryInfo $Dir))
        while ($stack.Count) {
            foreach ($fi in $stack.Pop().EnumerateFileSystemInfos()) {
                $n += 1
                if ($n -gt $Script:KeepTreeMax) { return [ordered]@{ fail = "more than $($Script:KeepTreeMax) entries below, not all checked" } }
                foreach ($p in $pats) { if ($fi.FullName -like $p) { return [ordered]@{ path = $fi.FullName } } }
                if ($fi -is [IO.DirectoryInfo] -and -not ($fi.Attributes -band [IO.FileAttributes]::ReparsePoint)) { $stack.Push($fi) }
            }
        }
    } catch { return [ordered]@{ fail = "entries below cannot be listed ($($_.Exception.GetType().Name))" } }
    return $null
}

function Get-KeepListMatch([string]$Path) {
    # the keep list entry that forbids deleting $Path, else $null; list not usable -> always a match (fail-closed)
    if (-not $KeepMaster.ok) { return [ordered]@{ entry = "(keep list not usable)"; line = 0; how = "fail-closed: $($KeepMaster.error)" } }
    $forms = @(Get-KeepForms $Path)
    foreach ($e in $KeepMaster.entries) {
        foreach ($c in $forms) {
            if ($e.wild) {
                # the path itself and every parent folder against the pattern
                $a = $c
                while ($a) {
                    if (@($e.patterns | Where-Object { $a -like $_ }).Count) {
                        $how = if ($a -ieq $c) { "matches the pattern" } else { "inside $a (matches the pattern)" }
                        return [ordered]@{ entry = $e.raw; line = $e.line; how = $how }
                    }
                    $a = [IO.Path]::GetDirectoryName($a)
                }
                # a parent of the folder the pattern looks in can hold matches
                foreach ($k in $e.prefixes) {
                    if (Test-Under $k $c) { return [ordered]@{ entry = $e.raw; line = $e.line; how = "contains $k (where the pattern matches)" } }
                }
                # a folder that holds (at any depth) an entry matching the pattern (KL-4: reports\*\package, x\*.zip)
                $t = Find-PatternInTree $c $e.patterns
                if ($t) {
                    $how = if ($t.Contains("fail")) { "contains kept (pattern): fail-closed, $($t.fail)" } else { "contains kept (pattern) $($t.path)" }
                    return [ordered]@{ entry = $e.raw; line = $e.line; how = $how }
                }
            } else {
                foreach ($k in $e.forms) {
                    if (Test-Under $c $k) {
                        $how = if ($c.TrimEnd('\') -ieq $k.TrimEnd('\')) { "is a kept path" } else { "inside kept $k" }
                        return [ordered]@{ entry = $e.raw; line = $e.line; how = $how }
                    }
                    if (Test-Under $k $c) { return [ordered]@{ entry = $e.raw; line = $e.line; how = "contains kept $k" } }
                }
            }
        }
    }
    return $null
}

function Test-KeepListBlocked($G, [string]$Path) {
    # called right before every deletion / selection: $true = never delete $Path (recorded once per group + path)
    $m = Get-KeepListMatch $Path
    if (-not $m) { return $false }
    $key = "$($G.group)|$Path".ToLowerInvariant()
    if (-not $Script:KeepBlockedSeen.ContainsKey($key)) {
        $Script:KeepBlockedSeen[$key] = $true
        [void]$Script:KeepBlocked.Add([ordered]@{ group = $G.group; path = $Path; entry = $m.entry; line = $m.line; how = $m.how })
        [void]$G.skipped.Add([ordered]@{ path = $Path; reason = "KEEP_LIST: $($m.how); entry '$($m.entry)' (keep list line $($m.line)): not deleted" })
    }
    return $true
}

if ($Apply -and $KeepListGiven) {
    # 1.4.15: -Apply reads only the master keep list of the project (a plan made with another list is not applied)
    $kg = @(Get-KeepForms ([IO.Path]::GetFullPath($KeepListGiven)))
    $kd = @(Get-KeepForms ([IO.Path]::GetFullPath($KeepListDefault)))
    if ($kg[$kg.Count - 1] -ine $kd[$kd.Count - 1]) {
        Write-Host "-Apply: -KeepListMaster must be empty or $KeepListDefault (given: $KeepListGiven). Nothing done." -ForegroundColor Red
        exit 2
    }
}
$KeepMaster = Read-KeepList $KeepListMaster
$Script:KeepTreeMax = 200000                      # entries listed below one candidate folder for a pattern, then blocked
$Script:KeepBlocked = New-Object System.Collections.ArrayList
$Script:KeepBlockedSeen = @{}
if (-not $KeepMaster.ok) {
    Write-Host "KEEP_LIST ERROR: $($KeepMaster.error). Fail-closed: nothing is deleted (every candidate counts as blocked)." -ForegroundColor Red
}

# never deleted, whatever a group finds (prefix match, case-insensitive, long paths: no 8.3 short names)
$Protected = [ordered]@{}
$Protected[$LocalApp.TrimEnd('\') + '\'] = "%LOCALAPPDATA%\DemandForecast"
$Protected[$ProgDir.TrimEnd('\') + '\'] = "installed versions"
$Protected[(Join-Path $ProjectRoot "dist") + '\'] = "dist\ (scripts\prune-artifacts.ps1 only)"
$Protected[(Join-Path $ProjectRoot "checkpoints") + '\'] = "checkpoints\"
if ($DataDir) {
    $Protected[(Join-Path $DataDir "db") + '\'] = "live database"
    $Protected[(Join-Path $DataDir "models") + '\'] = "models"
}

function Get-ProtectReason([string]$Path, [string]$Allow = "") {
    # path strings only say nothing about where a junction leads: any reparse point in the chain refuses the path.
    # $Allow = one protected key whose entries (strictly below it, never the key folder itself) a group may select:
    # installs (a version folder) and dist_versions (a package in dist\)
    $rp = Get-ReparseInChain $Path
    if ($rp) { return "reparse point in path: $rp" }
    $p = (Get-LongPath $Path) + '\'
    foreach ($k in $Protected.Keys) {
        if ($Allow -and $k -ieq $Allow -and $p.Length -gt $k.Length -and $p.StartsWith($k, [StringComparison]::OrdinalIgnoreCase)) { continue }
        if ($p.StartsWith($k, [StringComparison]::OrdinalIgnoreCase)) { return $Protected[$k] }
        if ($k.StartsWith($p, [StringComparison]::OrdinalIgnoreCase)) { return "contains $($Protected[$k])" }
    }
    if ((Split-Path $Path -Leaf) -like "app.db*") { return "database file" }
    return $null
}

function New-Group([string]$Name, [string[]]$Roots) {
    return [ordered]@{ group = $Name; roots = @($Roots); status = "ok"; note = ""; before_bytes = 0L; candidate_count = 0
                       candidate_bytes = 0L; after_bytes = 0L; after_is_projection = (-not $Apply); deleted_count = 0
                       deleted_bytes = 0L; candidates = (New-Object System.Collections.ArrayList)
                       kept_uncertain = (New-Object System.Collections.ArrayList)
                       skipped = (New-Object System.Collections.ArrayList); errors = (New-Object System.Collections.ArrayList) }
}

function Add-Candidate($G, [string]$Path, [string]$Kind, [long]$Bytes, [datetime]$Time, [string]$Reason, [string]$Allow = "") {
    $why = Get-ProtectReason $Path $Allow
    if ($why) { [void]$G.skipped.Add([ordered]@{ path = $Path; reason = "protected ($why)" }); return $null }
    if (Test-KeepListBlocked $G $Path) { return $null }
    $c = [ordered]@{ path = $Path; kind = $Kind; bytes = $Bytes; age_days = [math]::Round(($Now - $Time).TotalDays, 1)
                     last_write = $Time.ToString("s"); reason = $Reason }
    if ($Allow) { $c["allow"] = $Allow }
    [void]$G.candidates.Add($c)
    $G.candidate_count += 1
    $G.candidate_bytes += $Bytes
    return $c
}

function Add-Skip($G, [string]$Path, [string]$Reason) { [void]$G.skipped.Add([ordered]@{ path = $Path; reason = $Reason }) }

function Add-Uncertain($G, [string]$Path, [long]$Bytes, [string]$Reason) {
    # owner rule 08/11: not sure -> kept and listed
    [void]$G.kept_uncertain.Add([ordered]@{ path = $Path; bytes = $Bytes; reason = $Reason })
}

function Test-GroupRoot($G, [string]$Root) {
    # a group root that is, or lies under, a junction / symlink is never entered: reported, nothing selected in it
    $rp = Get-ReparseInChain $Root
    if (-not $rp) { return $true }
    Add-Skip $G $Root "reparse point in path ($rp): folder not entered, nothing deleted"
    return $false
}

function Add-TreeIssues($G, $Tree) {
    foreach ($r in $Tree.reparse) { Add-Skip $G $r "reparse point (junction / symlink): not followed, not deleted" }
    foreach ($e in $Tree.errors) { [void]$G.errors.Add($e) }
}

# ------------------------------------------------------------------ backups
function Get-BackupGroup {
    $root = Join-Path $ProjectRoot "backups"
    $g = New-Group "backups" @($root)
    if (-not (Test-GroupRoot $g $root)) { $g.status = "skipped"; $g.note = "reparse point in path: nothing selected"; return $g }
    if (-not (Test-Path -LiteralPath $root -PathType Container)) { $g.status = "skipped"; $g.note = "folder not found"; return $g }
    if (-not (Test-Path -LiteralPath $ProgDir -PathType Container)) {
        $g.status = "skipped"; $g.note = "install folder not found: install times unknown, nothing selected"; return $g
    }
    if (-not $Inst.ok) { $g.status = "skipped"; $g.note = "$($Inst.note): current version unknown, nothing selected"; return $g }
    # install times = version folders now + every install seen before (install-history.json keeps them after an old
    # version folder is removed; entries can also be added by hand: {"version": "...", "created": "yyyy-MM-ddTHH:mm:ss"})
    $hist = [ordered]@{}
    if (Test-Path -LiteralPath $HistFile -PathType Leaf) {
        try {
            foreach ($e in @((Get-Content -LiteralPath $HistFile -Raw -Encoding UTF8 | ConvertFrom-Json).installs)) {
                $t = [datetime]::ParseExact("$($e.created)", "s", $Inv)
                $hist["$($e.version)|$($t.ToString('s'))"] = [ordered]@{ version = "$($e.version)"; created = $t.ToString("s"); source = "$($e.source)" }
            }
        } catch { $g.status = "skipped"; $g.note = "install-history.json unreadable: nothing selected ($($_.Exception.Message))"; return $g }
    }
    foreach ($d in @(Get-ChildItem -LiteralPath $ProgDir -Directory -Force | Where-Object { -not (Test-Reparse $_) })) {
        $k = "$($d.Name)|$($d.CreationTime.ToString('s'))"
        if (-not $hist.Contains($k)) { $hist[$k] = [ordered]@{ version = $d.Name; created = $d.CreationTime.ToString("s"); source = "version folder" } }
    }
    $zips = @(); $configs = @(); $shas = @{}
    foreach ($i in @(Get-ChildItem -LiteralPath $root -Force)) {
        if (Test-Reparse $i) { Add-Skip $g $i.FullName "reparse point (junction / symlink): not followed, not deleted"; continue }
        $tree = $null
        if ($i.PSIsContainer) { $tree = Get-Tree $i.FullName; Add-TreeIssues $g $tree; $bytes = Get-Sum $tree.files } else { $bytes = $i.Length }
        $g.before_bytes += $bytes
        $t = $null
        if ($i.Name -match '^(?:backup|config)-(\d{8}-\d{6})-') {
            try { $t = [datetime]::ParseExact($Matches[1], "yyyyMMdd-HHmmss", $Inv) } catch { $t = $null }
        }
        if ($t -and -not $i.PSIsContainer -and $i.Name -match '^backup-\d{8}-\d{6}-(.+)\.zip$') {
            $kind = $Matches[1]
            $type = if ($kind -eq "manual" -or $kind -eq "cli") { $kind } elseif ($kind -like "pre*") { "pre" } else { "other" }
            $zips += [pscustomobject]@{ item = $i; name = $i.Name; t = $t; kind = $kind; type = $type; bytes = $bytes }
        } elseif ($t -and $i.Name -match '^config-\d{8}-\d{6}-(.+?)(\.json)?$') {
            $configs += [pscustomobject]@{ item = $i; t = $t; kind = $Matches[1]; bytes = $bytes; clean = ($null -eq $tree -or ($tree.reparse.Count -eq 0 -and $tree.errors.Count -eq 0)) }
        } elseif (-not $i.PSIsContainer -and $i.Name -like "*.zip.sha256") {
            $shas[$i.Name] = $i
        } else {
            Add-Skip $g $i.FullName "not a recognised backup file: kept"
        }
    }
    $keep = @{}
    $srt = @($zips | Sort-Object t, name)
    if ($srt.Count) { $keep[$srt[$srt.Count - 1].name] = "newest backup overall" }
    foreach ($z in $srt) {
        if (($Now - $z.t).TotalDays -le 7 -and -not $keep.ContainsKey($z.name)) { $keep[$z.name] = "backup of the last 7 days" }
    }
    foreach ($ver in $Inst.keep) {
        # cai_14x.py: backup reason "pre-1.4.6" -> backup-<stamp>-pre-146.zip (backup.py keeps letters, digits, - and _)
        $tag = "pre-" + $ver.Replace('.', '')
        $pre = @($srt | Where-Object { $_.kind -eq $tag -or $_.kind -like "$tag-*" -or $_.kind -like "${tag}_*" })
        if ($pre.Count -and -not $keep.ContainsKey($pre[$pre.Count - 1].name)) {
            $keep[$pre[$pre.Count - 1].name] = "newest $tag backup (before the install of $ver)"
        }
    }
    for ($k = 1; $k -lt $srt.Count; $k++) {
        # deploy-upgrade.ps1 takes a manual backup, then install.ps1 a cli one: that cli = the backup before an install.
        # Remembered in install-history.json, so it stays kept after the manual partner is removed.
        $a = $srt[$k - 1]; $b = $srt[$k]
        if ($b.type -eq "cli" -and $a.type -eq "manual" -and ($b.t - $a.t).TotalMinutes -le 6) {
            $key = "deploy-pair|$($b.t.ToString('s'))"
            if (-not $hist.Contains($key)) { $hist[$key] = [ordered]@{ version = "deploy-pair"; created = $b.t.ToString("s"); source = "manual + cli backup pair ($($b.name))" } }
        }
    }
    $Script:InstallHistory = @($hist.Values | Sort-Object { $_.created })
    # 08/11: only the installs of the current and the previous version keep backups (deploy pairs stay recorded in
    # install-history.json but no longer keep a backup by themselves)
    $installs = @($Script:InstallHistory | Where-Object { $Inst.keep -contains $_.version } |
                  ForEach-Object { [pscustomobject]@{ t = [datetime]::ParseExact($_.created, "s", $Inv); version = $_.version } } |
                  Sort-Object t)
    foreach ($ins in $installs) {
        $it = $ins.t
        $before = @($zips | Where-Object { $_.t -le $it } | Sort-Object t, name)
        if ($before.Count -eq 0) { continue }
        $nb = $before[$before.Count - 1]
        if (-not $keep.ContainsKey($nb.name)) { $keep[$nb.name] = "newest backup before install of $($ins.version) $($it.ToString('s'))" }
        foreach ($z in @($before | Where-Object { ($it - $_.t).TotalMinutes -le 20 })) {
            if (-not $keep.ContainsKey($z.name)) { $keep[$z.name] = "taken within 20 min before install of $($ins.version) $($it.ToString('s'))" }
        }
    }
    foreach ($z in $srt) {
        # keep list (18/11): a listed zip is kept like a retained one, so its .sha256 / config-* companions stay too
        if (-not $keep.ContainsKey($z.name) -and (Test-KeepListBlocked $g $z.item.FullName)) { $keep[$z.name] = "KEEP_LIST" }
    }
    $g["kept"] = New-Object System.Collections.ArrayList
    # 1.4.15: companions shown with their zip in the plan (report only, not in the plan hash); companion_of = the main
    # zip: a companion is deleted only when that zip is gone (Remove-Candidate)
    $comp = [ordered]@{}
    $g["companions_kept"] = New-Object System.Collections.ArrayList
    foreach ($z in $srt) {
        $sha = $shas[$z.name + ".sha256"]
        if ($keep.ContainsKey($z.name)) {
            [void]$g.kept.Add([ordered]@{ name = $z.name; bytes = $z.bytes; reason = $keep[$z.name] })
            if ($sha) { [void]$g.companions_kept.Add([ordered]@{ name = $sha.Name; bytes = $sha.Length; reason = "companion of kept $($z.name) ($($keep[$z.name]))" }) }
            continue
        }
        $zc = Add-Candidate $g $z.item.FullName "file" $z.bytes $z.t "backup outside the retention rule (type $($z.type))"
        $comp[$z.name] = [ordered]@{ zip = $z.name; zip_bytes = $z.bytes; zip_is_candidate = ($null -ne $zc); companions = (New-Object System.Collections.ArrayList) }
        if ($sha) {
            $sc = Add-Candidate $g $sha.FullName "file" $sha.Length $z.t "companion of deleted $($z.name)"
            if ($sc) { $sc["companion_of"] = $z.item.FullName; [void]$comp[$z.name].companions.Add([ordered]@{ name = $sha.Name; bytes = $sha.Length }) }
            else { [void]$g.companions_kept.Add([ordered]@{ name = $sha.Name; bytes = $sha.Length; reason = "not a candidate (protected / KEEP_LIST, see skipped)" }) }
        }
    }
    $zipNames = @{}
    foreach ($z in $zips) { $zipNames[$z.name + ".sha256"] = $true }
    foreach ($n in @($shas.Keys | Sort-Object)) {
        if (-not $zipNames.ContainsKey($n)) { [void]$g.companions_kept.Add([ordered]@{ name = $n; bytes = $shas[$n].Length; reason = ".sha256 without a matching backup zip" }) }
    }
    foreach ($c in $configs) {
        # companion = the backup of the same kind taken at most 30 min before the config copy
        $m = @($zips | Where-Object { $_.kind -eq $c.kind -and $_.t -le $c.t -and ($c.t - $_.t).TotalMinutes -le 30 } | Sort-Object t)
        if ($m.Count -eq 0) {
            Add-Skip $g $c.item.FullName "config copy without a matching backup: kept"
            [void]$g.companions_kept.Add([ordered]@{ name = $c.item.Name; bytes = $c.bytes; reason = "config copy without a matching backup" }); continue
        }
        $z = $m[$m.Count - 1]
        if ($keep.ContainsKey($z.name)) { [void]$g.companions_kept.Add([ordered]@{ name = $c.item.Name; bytes = $c.bytes; reason = "companion of kept $($z.name) ($($keep[$z.name]))" }); continue }
        if (-not $c.clean) {
            Add-Skip $g $c.item.FullName "companion folder contains a reparse point / unreadable entry: kept"
            [void]$g.companions_kept.Add([ordered]@{ name = $c.item.Name; bytes = $c.bytes; reason = "companion folder contains a reparse point / unreadable entry" }); continue
        }
        $kind = if ($c.item.PSIsContainer) { "dir" } else { "file" }
        $cc = Add-Candidate $g $c.item.FullName $kind $c.bytes $z.t "companion of deleted $($z.name)"
        if ($cc) { $cc["companion_of"] = $z.item.FullName; [void]$comp[$z.name].companions.Add([ordered]@{ name = $c.item.Name; bytes = $c.bytes }) }
        else { [void]$g.companions_kept.Add([ordered]@{ name = $c.item.Name; bytes = $c.bytes; reason = "not a candidate (protected / KEEP_LIST, see skipped)" }) }
    }
    $g["companions"] = @($comp.Values)
    $g.note = "kept versions: $($Inst.keep -join ', '), their installs known: $($installs.Count); backup zips: $($zips.Count), kept: $($keep.Count)"
    return $g
}

# ------------------------------------------------------------------ exports
function Get-ExportGroup {
    if (-not $DataDir) { $g = New-Group "exports" @(); $g.status = "skipped"; $g.note = $Storage.note; return $g }
    $root = Join-Path $DataDir "exports\du_bao"
    $g = New-Group "exports" @($root)
    if (-not (Test-GroupRoot $g $root)) { $g.status = "skipped"; $g.note = "reparse point in path: nothing selected"; return $g }
    if (-not (Test-Path -LiteralPath $root -PathType Container)) { $g.status = "skipped"; $g.note = "folder not found"; return $g }
    $days = @()
    foreach ($i in @(Get-ChildItem -LiteralPath $root -Force)) {
        if (Test-Reparse $i) { Add-Skip $g $i.FullName "reparse point (junction / symlink): not followed, not deleted"; continue }
        if (-not $i.PSIsContainer) { $g.before_bytes += $i.Length; continue }
        $tree = Get-Tree $i.FullName
        $bytes = Get-Sum $tree.files
        $g.before_bytes += $bytes
        if ($i.Name -notmatch '^\d{8}$') { continue }
        try { $d = [datetime]::ParseExact($i.Name, "yyyyMMdd", $Inv) } catch { continue }
        $days += [pscustomobject]@{ item = $i; d = $d; tree = $tree; bytes = $bytes }
    }
    # owner 08/11: the 30 newest day folders stay; a folder goes only when it is ALSO older than 30 days
    $newest = @{}
    foreach ($x in @($days | Sort-Object d -Descending | Select-Object -First 30)) { $newest[$x.item.Name] = $true }
    $boLimit = $Now.AddDays(-3)
    foreach ($x in $days) {
        $i = $x.item; $tree = $x.tree
        if (-not $newest.ContainsKey($i.Name) -and ($Today - $x.d).TotalDays -gt 30) {
            if ($tree.reparse.Count -or $tree.errors.Count) { Add-TreeIssues $g $tree; Add-Skip $g $i.FullName "contains a reparse point / unreadable entry: kept"; continue }
            [void](Add-Candidate $g $i.FullName "dir" $x.bytes $x.d "daily export folder outside the 30 newest days and older than 30 days ($($i.Name))")
            continue
        }
        # kept day: its earlier versions du_bao_YYYYMMDD_vK_bo.xlsx older than 3 days, only while a NEWER version file
        # du_bao_YYYYMMDD_vM.xlsx (M > K, not _bo) exists in the folder (a _TAM or other file does not count)
        $top = @($tree.files | Where-Object { $_.DirectoryName -ieq $i.FullName })
        $bo = @($top | Where-Object { $_.BaseName -match '_bo$' })
        if ($bo.Count -eq 0) { continue }
        $verRe = '^du_bao_' + $i.Name + '_v(\d+)$'
        $maxV = -1L
        foreach ($f in $top) {
            if ($f.Extension -ieq ".xlsx" -and $f.BaseName -match $verRe) { if ([long]$Matches[1] -gt $maxV) { $maxV = [long]$Matches[1] } }
        }
        $young = (($Today - $x.d).TotalDays -le 3)
        foreach ($f in $bo) {
            if ($f.Extension -ine ".xlsx" -or $f.BaseName -notmatch ('^du_bao_' + $i.Name + '_v(\d+)_bo$')) {
                Add-Uncertain $g $f.FullName $f.Length "_bo file not named du_bao_$($i.Name)_v<K>_bo.xlsx: kept"; continue
            }
            $k = [long]$Matches[1]
            if ($maxV -le $k) {
                Add-Uncertain $g $f.FullName $f.Length "no newer version file du_bao_$($i.Name)_v<M>.xlsx (M > $k) in the folder: kept"; continue
            }
            if ($young -or $f.LastWriteTime -ge $boLimit) { continue }
            [void](Add-Candidate $g $f.FullName "file" $f.Length $f.LastWriteTime "earlier version v$k of day $($i.Name) (_bo, newer v$maxV exists) older than 3 days")
        }
    }
    $g.note = "day folders: $($days.Count)"
    return $g
}

# ------------------------------------------------------------------ logs
function Get-LogGroup {
    $roots = @()
    if ($DataDir) { $roots += $Storage.logs }
    $roots += (Join-Path $ProjectRoot "logs")
    $uniq = @()
    foreach ($r in $roots) {
        $rp = [IO.Path]::GetFullPath($r).TrimEnd('\')
        $dup = $false
        foreach ($u in $uniq) { if (($rp + '\').StartsWith($u + '\', [StringComparison]::OrdinalIgnoreCase)) { $dup = $true } }
        if (-not $dup) { $uniq += $rp }
    }
    $g = New-Group "logs" $uniq
    if (-not $DataDir) { $g.note = "data log folder skipped: $($Storage.note)" }
    $limit = $Now.AddDays(-30)
    foreach ($root in $uniq) {
        if (-not (Test-GroupRoot $g $root)) { continue }
        if (-not (Test-Path -LiteralPath $root -PathType Container)) { continue }
        $tree = Get-Tree $root
        Add-TreeIssues $g $tree
        $g.before_bytes += Get-Sum $tree.files
        foreach ($f in $tree.files) {
            if ($f.Name -like "logs-archive-*.zip" -or $f.FullName -eq $HistFile -or $f.LastWriteTime -ge $limit) { continue }
            if (Test-InUse $f.FullName) { Add-Skip $g $f.FullName "file in use: not touched"; continue }
            $zip = Join-Path $f.DirectoryName ("logs-archive-{0}.zip" -f $f.LastWriteTime.ToString("yyyyMM"))
            $c = Add-Candidate $g $f.FullName "file" $f.Length $f.LastWriteTime "log older than 30 days (archived before deletion)"
            if ($c) { $c["archive"] = $zip }
        }
    }
    return $g
}

# ------------------------------------------------------------------ temporary DB copies
function Get-TmpGroup {
    if (-not $TmpRoot) { $g = New-Group "tmp" @(); $g.status = "skipped"; $g.note = $TmpSkipNote; return $g }   # 1.4.19: no folder known
    $g = New-Group "tmp" @($TmpRoot)
    if (-not (Test-GroupRoot $g $TmpRoot)) { $g.status = "skipped"; $g.note = "reparse point in path: nothing selected"; return $g }
    if (-not (Test-Path -LiteralPath $TmpRoot -PathType Container)) { $g.status = "skipped"; $g.note = "folder not found"; return $g }
    # Git Bash form of the folder on a command line: X:\work\tmp -> /x/work/tmp (-> \x\work\tmp after Replace)
    $bash = if ($TmpRoot -match '^([A-Za-z]):\\(.*)$') { ("\" + $Matches[1] + "\" + $Matches[2]).ToLowerInvariant() } else { $null }
    try {
        $procs = @(Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object { $_.CommandLine } |
                   ForEach-Object { [pscustomobject]@{ pid = $_.ProcessId; cmd = $_.CommandLine.ToLowerInvariant().Replace('/', '\') } })
    } catch { $g.status = "skipped"; $g.note = "process command lines unreadable: nothing selected"; return $g }
    $limit = $Now.AddHours(-$TmpMinAgeHours)
    $g.note = "older than $TmpMinAgeHours h; -TmpKeep: $(if ($TmpKeep.Count) { $TmpKeep -join ', ' } else { 'none' })"
    foreach ($i in @(Get-ChildItem -LiteralPath $TmpRoot -Force)) {
        if (Test-Reparse $i) { Add-Skip $g $i.FullName "reparse point (junction / symlink): not followed, not deleted"; continue }
        # age = newest creation / last write time (a copied file keeps an old last write time); Get-Tree never
        # enters a reparse point
        $newest = $i.LastWriteTime
        if ($i.CreationTime -gt $newest) { $newest = $i.CreationTime }
        $tree = $null
        if ($i.PSIsContainer) {
            $tree = Get-Tree $i.FullName
            $bytes = Get-Sum $tree.files
            foreach ($lst in @($tree.files, $tree.dirs)) {
                foreach ($x in $lst) {
                    if ($x.LastWriteTime -gt $newest) { $newest = $x.LastWriteTime }
                    if ($x.CreationTime -gt $newest) { $newest = $x.CreationTime }
                }
            }
        } else { $bytes = $i.Length }
        $g.before_bytes += $bytes
        if (@($TmpKeep | Where-Object { $_ -ieq $i.Name }).Count) { Add-Skip $g $i.FullName "kept by -TmpKeep"; continue }
        if ($newest -ge $limit) { continue }
        $needles = @($i.FullName.ToLowerInvariant())
        if ($bash) { $needles += ($bash + "\" + $i.Name.ToLowerInvariant()) }
        $users = @($procs | Where-Object { $p = $_; @($needles | Where-Object { $p.cmd.Contains($_) }).Count -gt 0 } | ForEach-Object { $_.pid })
        if ($users.Count) { Add-Skip $g $i.FullName "used by running process(es) $($users -join ', '): kept"; continue }
        if ($null -ne $tree -and ($tree.reparse.Count -or $tree.errors.Count)) { Add-TreeIssues $g $tree; Add-Skip $g $i.FullName "contains a reparse point / unreadable entry: kept"; continue }
        $files = if ($null -ne $tree) { $tree.files.ToArray() } else { @($i) }
        $open = @($files | Where-Object { $_.Name -match '\.(db|sqlite|sqlite3)(-wal|-shm|-journal)?$' -and (Test-InUse $_.FullName) })
        if ($open.Count) { Add-Skip $g $i.FullName "database file in use ($($open[0].Name)): kept"; continue }
        $kind = if ($i.PSIsContainer) { "dir" } else { "file" }
        $c = Add-Candidate $g $i.FullName $kind $bytes $newest "temporary entry older than $TmpMinAgeHours h, no running process uses it"
        if ($c) { $c["tmp_entry"] = $true }
    }
    return $g
}

# ------------------------------------------------------------------ old deploy staging folders in %TEMP%
function Get-DeployTempGroup {
    if (-not $env:TEMP -or -not [IO.Path]::IsPathRooted($env:TEMP)) { $g = New-Group "deploy_temp" @(); $g.status = "skipped"; $g.note = "TEMP not set"; return $g }
    $root = Get-LongPath $env:TEMP
    $g = New-Group "deploy_temp" @($root)
    if (-not (Test-GroupRoot $g $root)) { $g.status = "skipped"; $g.note = "reparse point in path: nothing selected"; return $g }
    if (-not (Test-Path -LiteralPath $root -PathType Container)) { $g.status = "skipped"; $g.note = "folder not found"; return $g }
    if ($null -eq (Get-ProcLines)) { $g.status = "skipped"; $g.note = "process command lines unreadable: nothing selected"; return $g }
    $limit = $Now.AddDays(-1)
    # only DemandForecast-deploy-<stamp> (deploy-upgrade.ps1 before 1.2.14); the managed DemandForecast-deploy\ is not
    # matched (deploy-upgrade.ps1 removes its own run folder)
    foreach ($i in @(Get-ChildItem -LiteralPath $root -Directory -Force | Where-Object { $_.Name -like "DemandForecast-deploy-*" })) {
        if (Test-Reparse $i) { Add-Skip $g $i.FullName "reparse point (junction / symlink): not followed, not deleted"; continue }
        $tree = Get-Tree $i.FullName
        $bytes = Get-Sum $tree.files
        $g.before_bytes += $bytes
        $newest = $i.LastWriteTime
        if ($i.CreationTime -gt $newest) { $newest = $i.CreationTime }
        foreach ($lst in @($tree.files, $tree.dirs)) {
            foreach ($x in $lst) {
                if ($x.LastWriteTime -gt $newest) { $newest = $x.LastWriteTime }
                if ($x.CreationTime -gt $newest) { $newest = $x.CreationTime }
            }
        }
        if ($newest -ge $limit) { continue }
        $users = @(Get-PathUsers $i.FullName)
        if ($users.Count) { Add-Skip $g $i.FullName "used by running process(es) $($users -join ', '): kept"; continue }
        if ($tree.reparse.Count -or $tree.errors.Count) { Add-TreeIssues $g $tree; Add-Skip $g $i.FullName "contains a reparse point / unreadable entry: kept"; continue }
        [void](Add-Candidate $g $i.FullName "dir" $bytes $newest "deploy staging folder older than 1 day, no running process uses it")
    }
    return $g
}

# ------------------------------------------------------------------ finished Claude Code sessions in %TEMP%\claude
$SessionRe = '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'

function Get-SessionUsers([string]$Path, [string]$Session) {
    # pids naming the session folder (long / 8.3 / Git Bash form, Get-PathUsers) or the session id; $null = unreadable
    $procs = Get-ProcLines
    if ($null -eq $procs) { return $null }
    $sid = $Session.ToLowerInvariant()
    return @(@(Get-PathUsers $Path) + @($procs | Where-Object { $_.text.Contains($sid) } | ForEach-Object { $_.pid }) | Sort-Object -Unique)
}

function Get-TranscriptTime([string]$Session) {
    # newest last write time of the session transcript <projects>\<any project>\<id>.jsonl and of <projects>\<any
    # project>\<id>\** (subagent transcripts), READ ONLY; $null = none found. A session resumed with --resume names no
    # id / path on its command line: its transcript is what shows it is still running.
    if (-not $ProjRootClaude -or -not (Test-Path -LiteralPath $ProjRootClaude -PathType Container)) { return $null }
    $newest = $null
    foreach ($d in @(Get-ChildItem -LiteralPath $ProjRootClaude -Directory -Force | Where-Object { -not (Test-Reparse $_) })) {
        $f = Join-Path $d.FullName "$Session.jsonl"
        if (Test-Path -LiteralPath $f -PathType Leaf) {
            $t = (Get-Item -LiteralPath $f -Force).LastWriteTime
            if ($null -eq $newest -or $t -gt $newest) { $newest = $t }
        }
        $sd = Join-Path $d.FullName $Session
        if (Test-Path -LiteralPath $sd -PathType Container) {
            $tr = Get-Tree $sd
            foreach ($x in $tr.files) { if ($null -eq $newest -or $x.LastWriteTime -gt $newest) { $newest = $x.LastWriteTime } }
        }
    }
    return $newest
}

function Get-ClaudeTempGroup {
    if (-not $ClaudeRoot) { $g = New-Group "claude_temp" @(); $g.status = "skipped"; $g.note = "TEMP not set and no -ClaudeTempRoot"; return $g }
    $g = New-Group "claude_temp" @($ClaudeRoot)
    if (-not (Test-GroupRoot $g $ClaudeRoot)) { $g.status = "skipped"; $g.note = "reparse point in path: nothing selected"; return $g }
    if (-not (Test-Path -LiteralPath $ClaudeRoot -PathType Container)) { $g.status = "skipped"; $g.note = "folder not found"; return $g }
    if ($null -eq (Get-ProcLines)) { $g.status = "skipped"; $g.note = "process command lines unreadable: nothing selected"; return $g }
    $limit = $Now.AddHours(-$ClaudeMinAgeHours)
    $trn = if ($ProjRootClaude -and (Test-Path -LiteralPath $ProjRootClaude -PathType Container)) { $ProjRootClaude } else { "none found ($ProjRootClaude): folder age only" }
    $g.note = "session folders <project>\<GUID> older than $ClaudeMinAgeHours h (before = these folders only); transcripts: $trn; -ClaudeKeep: $(if ($ClaudeKeep.Count) { $ClaudeKeep -join ', ' } else { 'none' })"
    # only <root>\<project>\<GUID>: files under the root, project folders themselves and non-GUID folders are ignored
    foreach ($p in @(Get-ChildItem -LiteralPath $ClaudeRoot -Directory -Force)) {
        if (Test-Reparse $p) { Add-Skip $g $p.FullName "reparse point (junction / symlink): not followed, not deleted"; continue }
        foreach ($i in @(Get-ChildItem -LiteralPath $p.FullName -Directory -Force | Where-Object { $_.Name -match $SessionRe })) {
            if (Test-Reparse $i) { Add-Skip $g $i.FullName "reparse point (junction / symlink): not followed, not deleted"; continue }
            $tree = Get-Tree $i.FullName
            $bytes = Get-Sum $tree.files
            $g.before_bytes += $bytes
            $sid = $i.Name.ToLowerInvariant()
            $k = @($ClaudeKeep | Where-Object { $sid.StartsWith($_) })
            if ($k.Count) { Add-Skip $g $i.FullName "kept by -ClaudeKeep ($($k[0]))"; continue }
            $newest = $i.LastWriteTime
            if ($i.CreationTime -gt $newest) { $newest = $i.CreationTime }
            foreach ($lst in @($tree.files, $tree.dirs)) {
                foreach ($x in $lst) {
                    if ($x.LastWriteTime -gt $newest) { $newest = $x.LastWriteTime }
                    if ($x.CreationTime -gt $newest) { $newest = $x.CreationTime }
                }
            }
            if ($newest -ge $limit) { continue }
            $tt = Get-TranscriptTime $sid
            if ($null -ne $tt -and $tt -ge $limit) { Add-Skip $g $i.FullName "session transcript written $($tt.ToString('s')) (newer than $ClaudeMinAgeHours h): session may be running, kept"; continue }
            $users = @(Get-SessionUsers $i.FullName $sid)
            if ($users.Count) { Add-Skip $g $i.FullName "used by running process(es) $($users -join ', '): kept"; continue }
            if ($tree.reparse.Count -or $tree.errors.Count) { Add-TreeIssues $g $tree; Add-Skip $g $i.FullName "contains a reparse point / unreadable entry: kept"; continue }
            $open = @($tree.files | Where-Object { $_.Name -match '\.(db|sqlite|sqlite3)(-wal|-shm|-journal)?$' -and (Test-InUse $_.FullName) })
            if ($open.Count) { Add-Skip $g $i.FullName "database file in use ($($open[0].Name)): kept"; continue }
            $c = Add-Candidate $g $i.FullName "dir" $bytes $newest "finished Claude Code session: folder and transcript older than $ClaudeMinAgeHours h, no running process names it"
            if ($c) { $c["session_id"] = $sid }
        }
    }
    return $g
}

# ------------------------------------------------------------------ packaged experiments
function Get-ReportGroup {
    $root = Join-Path $ProjectRoot "reports"
    $g = New-Group "reports" @($root)
    if (-not (Test-GroupRoot $g $root)) { $g.status = "skipped"; $g.note = "reparse point in path: nothing selected"; return $g }
    $keepFile = if ($KeepListFile) { $KeepListFile } else { Join-Path $PSScriptRoot "don_dep_giu.txt" }
    if (-not (Test-Path -LiteralPath $keepFile -PathType Leaf)) { $g.status = "skipped"; $g.note = "keep list not found: $keepFile"; return $g }
    if (-not (Test-Path -LiteralPath $root -PathType Container)) { $g.status = "skipped"; $g.note = "folder not found"; return $g }
    $keepList = @{}
    foreach ($line in Get-Content -LiteralPath $keepFile) {
        $s = $line.Trim()
        if ($s -and -not $s.StartsWith("#")) { $keepList[$s] = $true }
    }
    # concluded experiments (owner 08/11): optional list next to the keep list; missing = none
    $doneList = @{}
    $doneFile = if ($ConcludedListFile) { $ConcludedListFile } else { Join-Path $PSScriptRoot "don_dep_ket_luan.txt" }
    if (Test-Path -LiteralPath $doneFile -PathType Leaf) {
        foreach ($line in Get-Content -LiteralPath $doneFile) {
            $s = $line.Trim()
            if ($s -and -not $s.StartsWith("#")) { $doneList[$s] = $true }
        }
    }
    $g.note = "keep list: $($keepList.Count) folder(s) ($keepFile); concluded list: $($doneList.Count) folder(s) ($doneFile)"
    foreach ($n in @($doneList.Keys)) {
        if (-not (Test-Path -LiteralPath (Join-Path $root $n) -PathType Container)) { Add-Skip $g (Join-Path $root $n) "listed in don_dep_ket_luan.txt but not found" }
    }
    $dataExt = @(".parquet", ".csv", ".zip")
    $interExt = @(".parquet", ".pkl", ".npz", ".npy", ".log", ".tmp", ".feather")
    $alwaysKeep = @(".py", ".ps1", ".sql", ".ipynb", ".sh", ".r", ".bat", ".md", ".json", ".txt", ".yaml", ".yml")   # code / text
    foreach ($d in @(Get-ChildItem -LiteralPath $root -Directory -Force)) {
        if (Test-Reparse $d) { Add-Skip $g $d.FullName "reparse point (junction / symlink): not followed, not deleted"; continue }
        $pk = @(Get-ChildItem -LiteralPath $d.FullName -Directory -Force | Where-Object { $_.Name -like "package*" -and -not (Test-Reparse $_) } |
                ForEach-Object { $_.Name })
        $done = $doneList.ContainsKey($d.Name)
        if ($pk.Count -eq 0 -and -not $done) { continue }
        if ($keepList.ContainsKey($d.Name)) { Add-Skip $g $d.FullName "in keep list (don_dep_giu.txt)"; continue }
        $tree = Get-Tree $d.FullName
        Add-TreeIssues $g $tree
        $g.before_bytes += Get-Sum $tree.files
        $sup = if ($done) { Get-Superseded $tree.files } else { [pscustomobject]@{ sup = @{}; variant = @{} } }
        foreach ($f in $tree.files) {
            $rel = $f.FullName.Substring($d.FullName.Length + 1)
            $parts = $rel.Split('\')
            $inPk = ($parts.Count -gt 1 -and $pk -contains $parts[0])               # inside a package folder
            $ext = $f.Extension.ToLowerInvariant()
            if ($pk.Count -and -not $inPk -and $f.Extension -ne ".md" -and $f.Name -notlike "package*" -and
                (($dataExt -contains $ext) -or $f.Name -like "order_lines*")) {
                [void](Add-Candidate $g $f.FullName "file" $f.Length $f.LastWriteTime "data file of packaged experiment $($d.Name) outside its package folder")
                continue
            }
            if (-not $done -or $alwaysKeep -contains $ext) { continue }
            $why = $null
            if ($interExt -contains $ext) { $why = "intermediate data file ($ext)" }
            elseif ($sup.sup.ContainsKey($f.FullName)) { $why = "superseded by $($sup.sup[$f.FullName])" }
            elseif ($sup.variant.ContainsKey($f.FullName)) {
                Add-Uncertain $g $f.FullName $f.Length "variant $($sup.variant[$f.FullName]) of concluded experiment $($d.Name) (letter suffix): kept"; continue
            }
            if (-not $why) { continue }
            if ($inPk) { Add-Uncertain $g $f.FullName $f.Length "inside package folder $($parts[0]) of concluded experiment $($d.Name) ($why): kept"; continue }
            if (Test-InUse $f.FullName) { Add-Skip $g $f.FullName "file in use: not touched"; continue }
            [void](Add-Candidate $g $f.FullName "file" $f.Length $f.LastWriteTime "concluded experiment $($d.Name): $why")
        }
    }
    return $g
}

function Get-Superseded($Files) {
    # .sup: FullName -> name of the newer version: stem <base>_v<N>, same folder, same extension, a higher plain N exists.
    # .variant: FullName -> stem of a lettered version <base>_v<N><letters> (_v3b: a variant, not a newer version) of a
    # base that has other versions: kept (kept_uncertain), and never counted as superseding another file
    $groups = @{}
    foreach ($f in $Files) {
        if ($f.BaseName -notmatch '^(.+)_v(\d+)([A-Za-z]*)$') { continue }
        $key = "$($f.DirectoryName)|$($Matches[1])|$($f.Extension)".ToLowerInvariant()
        if (-not $groups.ContainsKey($key)) { $groups[$key] = New-Object System.Collections.ArrayList }
        [void]$groups[$key].Add([pscustomobject]@{ f = $f; n = [long]$Matches[2]; s = $Matches[3].ToLowerInvariant() })
    }
    $res = [pscustomobject]@{ sup = @{}; variant = @{} }
    foreach ($lst in $groups.Values) {
        if ($lst.Count -lt 2) { continue }
        foreach ($x in @($lst | Where-Object { $_.s })) { $res.variant[$x.f.FullName] = $x.f.BaseName }
        $plain = @($lst | Where-Object { -not $_.s } | Sort-Object n)
        if ($plain.Count -lt 2) { continue }
        $top = $plain[$plain.Count - 1]
        foreach ($x in $plain) {
            if ($x.n -lt $top.n) { $res.sup[$x.f.FullName] = $top.f.Name }
        }
    }
    return $res
}

# ------------------------------------------------------------------ installed version folders
function Get-TaskActionVersions([string]$Text, [string]$Base) {
    # versions x.y.z whose folder <Base>\<x.y.z> (or something inside it) a task action names; %VAR% expanded, / -> \;
    # the version must end at \ " ' a blank or the end (1.4.30 never counts as 1.4.3)
    $txt = [Environment]::ExpandEnvironmentVariables($Text).ToLowerInvariant().Replace('/', '\')
    $pre = [regex]::Escape($Base.ToLowerInvariant().TrimEnd('\') + '\')
    $bs = [string][char]92
    $re = $pre + '(\d+\.\d+\.\d+)(?=' + [regex]::Escape($bs) + '|"|''|\s|$)'
    return @([regex]::Matches($txt, $re) | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique)
}

function Get-InstallGroup {
    $g = New-Group "installs" @($ProgDir)
    if (-not (Test-GroupRoot $g $ProgDir)) { $g.status = "skipped"; $g.note = "reparse point in path: nothing selected"; return $g }
    if (-not $Inst.ok) { $g.status = "skipped"; $g.note = "$($Inst.note): nothing selected"; return $g }
    if ($null -eq (Get-ProcLines)) { $g.status = "skipped"; $g.note = "process command lines unreadable: nothing selected"; return $g }
    $g.note = $Inst.note
    $allow = $ProgDir.TrimEnd('\') + '\'
    # a version folder named in a scheduled task action (program, arguments, working folder) is kept
    $taskVers = @{}
    try {
        foreach ($t in @(Get-ScheduledTask -ErrorAction Stop)) {
            foreach ($a in @($t.Actions)) {
                foreach ($v in @(Get-TaskActionVersions "$($a.Execute) $($a.Arguments) $($a.WorkingDirectory)" $ProgDir)) {
                    $taskVers[$v] = (@($taskVers[$v], $t.TaskName) | Where-Object { $_ }) -join ', '
                }
            }
        }
    } catch { $g.status = "skipped"; $g.note = "scheduled tasks unreadable: nothing selected"; return $g }
    foreach ($i in @(Get-ChildItem -LiteralPath $ProgDir -Directory -Force)) {
        if (Test-Reparse $i) { Add-Skip $g $i.FullName "reparse point (junction / symlink): not followed, not deleted"; continue }
        $tree = Get-Tree $i.FullName
        $bytes = Get-Sum $tree.files
        $g.before_bytes += $bytes
        if ($i.Name -notmatch '^\d+\.\d+\.\d+$') { Add-Uncertain $g $i.FullName $bytes "not a version folder x.y.z: kept"; continue }
        if ($Inst.keep -contains $i.Name) { continue }
        if ([version]$i.Name -gt [version]$Inst.current) { Add-Uncertain $g $i.FullName $bytes "newer than the current version $($Inst.current): kept"; continue }
        if ($taskVers.ContainsKey($i.Name)) { Add-Uncertain $g $i.FullName $bytes "named in scheduled task(s) $($taskVers[$i.Name]): kept"; continue }
        $users = @(Get-PathUsers $i.FullName)
        if ($users.Count) { Add-Skip $g $i.FullName "used by running process(es) $($users -join ', '): kept"; continue }
        if ($tree.reparse.Count -or $tree.errors.Count) { Add-TreeIssues $g $tree; Add-Skip $g $i.FullName "contains a reparse point / unreadable entry: kept"; continue }
        $c = Add-Candidate $g $i.FullName "dir" $bytes $i.CreationTime "installed version $($i.Name) is neither the current ($($Inst.current)) nor the previous ($($Inst.previous))" $allow
        if ($c) { $c["install_version"] = $i.Name }
    }
    return $g
}

# ------------------------------------------------------------------ dist folders: packages of other versions
function Get-DistVersionGroup {
    $roots = @(Join-Path $ProjectRoot "dist")
    $wt = Join-Path $ProjectRoot "worktrees"
    if ((Test-Path -LiteralPath $wt -PathType Container) -and -not (Get-ReparseInChain $wt)) {
        foreach ($w in @(Get-ChildItem -LiteralPath $wt -Directory -Force | Where-Object { -not (Test-Reparse $_) })) { $roots += (Join-Path $w.FullName "dist") }
    }
    $g = New-Group "dist_versions" $roots
    if (-not $Inst.ok) { $g.status = "skipped"; $g.note = "$($Inst.note): nothing selected"; return $g }
    $keepV = @(@($Inst.keep) + @($DistKeep) | Sort-Object -Unique)
    $g.note = "kept versions: $($keepV -join ', ')"
    $allow = (Join-Path $ProjectRoot "dist") + '\'
    foreach ($r in $roots) {
        if (-not (Test-Path -LiteralPath $r)) { continue }
        if (-not (Test-GroupRoot $g $r)) { continue }
        if (-not (Test-Path -LiteralPath $r -PathType Container)) { continue }
        foreach ($i in @(Get-ChildItem -LiteralPath $r -Force | Where-Object { $_.Name -like "DemandForecast-*" })) {
            if (Test-Reparse $i) { Add-Skip $g $i.FullName "reparse point (junction / symlink): not followed, not deleted"; continue }
            $tree = $null
            if ($i.PSIsContainer) { $tree = Get-Tree $i.FullName; $bytes = Get-Sum $tree.files } else { $bytes = $i.Length }
            $g.before_bytes += $bytes
            if ($i.Name -notmatch '^DemandForecast-(\d+\.\d+\.\d+)(?=$|[-.])') { Add-Uncertain $g $i.FullName $bytes "no version x.y.z in the name: kept"; continue }
            $v = $Matches[1]
            if ($keepV -contains $v) { continue }
            if ([version]$v -gt [version]$Inst.current) { Add-Uncertain $g $i.FullName $bytes "version $v newer than the current version $($Inst.current): kept"; continue }
            if ($null -ne $tree -and ($tree.reparse.Count -or $tree.errors.Count)) { Add-TreeIssues $g $tree; Add-Skip $g $i.FullName "contains a reparse point / unreadable entry: kept"; continue }
            $kind = if ($i.PSIsContainer) { "dir" } else { "file" }
            [void](Add-Candidate $g $i.FullName $kind $bytes $i.LastWriteTime "package entry of version $v (kept: $($keepV -join ', '))" $allow)
        }
    }
    return $g
}

# ------------------------------------------------------------------ worktrees (information only)
function Get-WorktreeInfo {
    $res = New-Object System.Collections.ArrayList
    $wt = Join-Path $ProjectRoot "worktrees"
    if (-not (Test-Path -LiteralPath $wt -PathType Container) -or (Get-ReparseInChain $wt)) { return , $res }
    $git = Get-Command git.exe -ErrorAction SilentlyContinue
    $ErrorActionPreference = "Continue"           # git writes to stderr; only its exit code / output matter here
    foreach ($w in @(Get-ChildItem -LiteralPath $wt -Directory -Force | Where-Object { -not (Test-Reparse $_) })) {
        if (-not (Test-Path -LiteralPath (Join-Path $w.FullName ".git"))) { continue }
        $info = [ordered]@{ path = $w.FullName; branch = ""; version = ""; clean = $false; pushed = $false; tag = $false
                            installed = $false; can_remove = $false; reason = "" }
        $init = Join-Path $w.FullName "backend\app\__init__.py"
        if (Test-Path -LiteralPath $init -PathType Leaf) {
            $m = Select-String -LiteralPath $init -Pattern '^__version__\s*=\s*"(\d+\.\d+\.\d+)"' | Select-Object -First 1
            if ($m) { $info.version = $m.Matches[0].Groups[1].Value }
        }
        if (-not $git) { $info.reason = "git not found"; [void]$res.Add($info); continue }
        $info.branch = "$(& $git.Source -C $w.FullName branch --show-current 2>$null)".Trim()
        $st = @(& $git.Source -C $w.FullName --no-optional-locks status --porcelain 2>$null)
        $info.clean = ($LASTEXITCODE -eq 0 -and $st.Count -eq 0)
        $rb = @(& $git.Source -C $w.FullName branch -r --contains HEAD 2>$null)
        $info.pushed = ($LASTEXITCODE -eq 0 -and $rb.Count -gt 0)
        if ($info.version) {
            $tg = @(& $git.Source -C $w.FullName tag -l "v$($info.version)" 2>$null)
            $info.tag = ($tg.Count -gt 0)
            $info.installed = ($Inst.versions -contains $info.version)
        }
        $why = @()
        if (-not $info.version) { $why += "version unknown" }
        if (-not $info.clean) { $why += "uncommitted changes (or git status failed)" }
        if (-not $info.pushed) { $why += "HEAD not on a remote-tracking branch" }
        if ($info.version -and -not $info.tag) { $why += "tag v$($info.version) not found" }
        if ($info.version -and -not $info.installed) { $why += "version not installed" }
        $info.can_remove = ($why.Count -eq 0)
        $info.reason = if ($why.Count) { $why -join "; " } else { "clean, pushed, tagged, installed (remove with scripts\ops\archive_worktree.py)" }
        [void]$res.Add($info)
    }
    return , $res
}

# ------------------------------------------------------------------ dist (own retention script)
function Get-DistGroup {
    $prune = Join-Path $ProjectRoot "scripts\prune-artifacts.ps1"
    $roots = @((Join-Path $ProjectRoot "dist"), (Join-Path $ProjectRoot "release"))
    $g = New-Group "dist" $roots
    $bad = @($roots | Where-Object { -not (Test-GroupRoot $g $_) })
    if ($bad.Count) { $g.status = "skipped"; $g.note = "reparse point in dist\ / release\ path: prune-artifacts.ps1 not run"; return $g }
    if (-not (Test-Path -LiteralPath $prune -PathType Leaf)) { $g.status = "skipped"; $g.note = "scripts\prune-artifacts.ps1 not found"; return $g }
    $issues = 0
    foreach ($r in $roots) {
        if (Test-Path -LiteralPath $r -PathType Container) {
            $t = Get-Tree $r; Add-TreeIssues $g $t; $g.before_bytes += Get-Sum $t.files
            $issues += $t.reparse.Count + $t.errors.Count
        }
    }
    if ($issues) {
        # prune-artifacts.ps1 enumerates with -Recurse (follows junctions in PS 5.1) and deletes with Remove-Item -Recurse:
        # it never runs (plan or apply) while anything under dist\ / release\ is a reparse point or unreadable
        $g.status = "skipped"; $g.note = "reparse point / unreadable entry under dist\ / release\: prune-artifacts.ps1 not run"; return $g
    }
    $p = @{}
    $pk = @(@($DistKeep) + @(if ($Inst.ok) { $Inst.keep }) | Sort-Object -Unique)    # + current / previous (08/11)
    if ($pk.Count) { $p["Keep"] = $pk }
    try { $out = @(& $prune @p *>&1 | ForEach-Object { "$_" }) }
    catch { [void]$g.errors.Add("prune-artifacts.ps1 (plan): $($_.Exception.Message)"); $g.status = "error"; return $g }
    $g["plan"] = $out
    foreach ($line in $out) {
        if ($line -notmatch '^DELETE\s+\S+ MB  (.+?)  - (.*)$') { continue }
        $path = Join-Path $ProjectRoot $Matches[1]
        $reason = $Matches[2]
        if (-not (Test-Path -LiteralPath $path)) { continue }
        # keep list: a kept plan entry stops prune-artifacts.ps1 -Apply (Invoke-DistApply)
        if (Test-KeepListBlocked $g $path) { $g["keep_list_blocked"] = $true; continue }
        $it = Get-Item -LiteralPath $path -Force
        if ($it.PSIsContainer) { $t = Get-Tree $path; $bytes = Get-Sum $t.files } else { $bytes = $it.Length }
        # listed only: dist\ is protected here, deletion is left to prune-artifacts.ps1 itself
        $c = [ordered]@{ path = $path; kind = $(if ($it.PSIsContainer) { "dir" } else { "file" }); bytes = $bytes
                         age_days = [math]::Round(($Now - $it.LastWriteTime).TotalDays, 1); last_write = $it.LastWriteTime.ToString("s")
                         reason = "prune-artifacts.ps1: $reason" }
        [void]$g.candidates.Add($c)
        $g.candidate_count += 1
        $g.candidate_bytes += $bytes
    }
    $g.note = if ($IncludeDist) { "plan of scripts\prune-artifacts.ps1; -IncludeDist: deleted by it with -Apply" } else { "plan of scripts\prune-artifacts.ps1 only (-IncludeDist not given: never deleted)" }
    return $g
}

# ------------------------------------------------------------------ apply
# items log (1.4.15): with -Apply one JSON line per event in <project>\logs\don_dep\don_dep-<stamp>.items.jsonl, appended
# (open, write, close) line by line, so a run that dies in the middle still shows what it was deleting
$Script:ItemsLog = $null
$Script:ItemsSeq = 0
$Script:ItemsLogged = @{}
$Script:ItemsLogError = ""

function Add-ItemsLine($Rec) {
    # $true = the line is in the file; never throws (a failure is kept in ItemsLogError)
    if (-not $Script:ItemsLog) { $Script:ItemsLogError = "items log not open"; return $false }
    $d = Get-Date
    $Script:ItemsSeq += 1
    $o = [ordered]@{ t = $d.ToString("s"); t_utc = $d.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ"); seq = $Script:ItemsSeq }
    foreach ($k in $Rec.Keys) { $o[$k] = $Rec[$k] }
    try {
        [IO.File]::AppendAllText($Script:ItemsLog, ($o | ConvertTo-Json -Compress -Depth 4) + "`n", (New-Object Text.UTF8Encoding $false))
        return $true
    } catch { $Script:ItemsLogError = $_.Exception.Message; return $false }
}

function Write-ItemLine($G, [string]$Path, [string]$Kind, $Bytes, [string]$Phase, [string]$Action, [string]$Reason) {
    # one entry line (phase intent | result); a result line written marks the entry as logged
    $ok = Add-ItemsLine ([ordered]@{ phase = $Phase; group = $G.group; path = $Path; kind = $Kind; bytes = $Bytes; action = $Action
                                     reason = $Reason; plan_hash = $Script:PlanHashNow; mode = $Script:mode })
    if ($ok -and $Phase -eq "result") { $Script:ItemsLogged["$($G.group)|$Path".ToLowerInvariant()] = $true }
    return $ok
}

function Get-ItemAction([string]$Reason) {
    if ($Reason.StartsWith("KEEP_LIST") -or $Reason.StartsWith("refused, protected") -or $Reason.StartsWith("protected")) { return "blocked" }
    return "skipped"
}

function Get-ItemReason($G, $C) {
    # action + reason of an entry from what its group recorded (last skip of the path, else last error naming it)
    $sk = @($G.skipped | Where-Object { $_.path -eq $C.path })
    if ($sk.Count) { $r = "$($sk[$sk.Count - 1].reason)"; return @((Get-ItemAction $r), $r) }
    $pre = @("$($C.path):")
    if ($C.Contains("archive")) { $pre += "$($C.archive):" }
    $er = @($G.errors | Where-Object { $e = "$_"; @($pre | Where-Object { $e.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }).Count -gt 0 })
    if ($er.Count) { $r = "$($er[$er.Count - 1])"; return @($(if ($r.Contains("refused, protected")) { "blocked" } else { "error" }), $r) }
    return @("not_deleted", "")
}

function Test-MainZipGone([string]$Zip) {
    # $true only when the main zip is certainly gone (not found); any other answer keeps the companion
    try { [void](Get-Item -LiteralPath $Zip -Force -ErrorAction Stop); return $false }
    catch [Management.Automation.ItemNotFoundException] { return $true }
    catch { return $false }
}

function Remove-Candidate($G, $C) {
    # 1.4.15: one result line per entry in the items log (the skip / error this entry just recorded); the intent line
    # and the deleted line are written next to Remove-Item
    $ns = $G.skipped.Count; $ne = $G.errors.Count
    Remove-CandidateOnce $G $C
    if ($Script:ItemsLogged.ContainsKey("$($G.group)|$($C.path)".ToLowerInvariant())) { return }
    $er = if ($G.errors.Count -gt $ne) { "$($G.errors[$G.errors.Count - 1])" } else { "" }
    if ($C.Contains("deleted") -and $C.deleted) {
        # deleted, only its deleted line was not written: still "deleted", not "error"
        $a = "deleted"
        $r = if ($er) { "items log write failed: $er" } else { "items log write failed" }
    } elseif ($G.skipped.Count -gt $ns) {
        $r = "$($G.skipped[$G.skipped.Count - 1].reason)"
        $a = Get-ItemAction $r
        if ($er) { $r += " (error: $er)" }
    } elseif ($er) {
        $r = $er
        $a = if ($er.Contains("refused, protected")) { "blocked" } else { "error" }
    } else {
        $a, $r = Get-ItemReason $G $C          # e.g. a keep list block recorded before for this path
        if (-not $r) { $r = "no reason recorded" }
    }
    if (-not (Write-ItemLine $G $C.path $C.kind $C.bytes "result" $a $r)) { [void]$G.errors.Add("$($C.path): items log line not written ($Script:ItemsLogError)") }
}

function Remove-CandidateOnce($G, $C) {
    $p = $C.path
    $allow = if ($C.Contains("allow")) { $C.allow } else { "" }
    $why = Get-ProtectReason $p $allow
    if ($why) { [void]$G.errors.Add("${p}: refused, protected ($why)"); return }
    # 1.4.15 (S-a): a keep list check that fails is fail-closed (not deleted, error, exit 1)
    try { $kept = Test-KeepListBlocked $G $p }
    catch { [void]$G.errors.Add("${p}: keep list check failed: $($_.Exception.Message): not deleted"); return }
    if ($kept) { return }
    try {
        if (-not (Test-Path -LiteralPath $p)) { Add-Skip $G $p "gone before deletion"; return }
        $it = Get-Item -LiteralPath $p -Force
        if (Test-Reparse $it) { Add-Skip $G $p "reparse point at deletion time: not deleted"; return }
        if ($C.Contains("install_version")) {
            # checked again right before the deletion: current.txt still readable and naming another version, the
            # folder still not used by a running process (process list read again)
            $inst2 = Read-InstallState
            if (-not $inst2.ok -or $inst2.keep -contains $C.install_version -or -not $it.PSIsContainer -or
                [version]$C.install_version -gt [version]$inst2.current) {
                Add-Skip $G $p "current / previous version changed or current.txt unreadable at deletion time: not deleted"; return
            }
            $Script:ProcLines = $null
            if ($null -eq (Get-ProcLines)) { Add-Skip $G $p "process list unreadable at deletion time: not deleted"; return }
            $users = @(Get-PathUsers $p)
            if ($users.Count) { Add-Skip $G $p "used by running process(es) $($users -join ', ') at deletion time: not deleted"; return }
        }
        if ($C.Contains("session_id")) {
            # claude_temp: process list read again, age and open database files checked again right before the deletion
            $Script:ProcLines = $null
            if ($null -eq (Get-ProcLines)) { Add-Skip $G $p "process list unreadable at deletion time: not deleted"; return }
            $users = @(Get-SessionUsers $p $C.session_id)
            if ($users.Count) { Add-Skip $G $p "used by running process(es) $($users -join ', ') at deletion time: not deleted"; return }
            $t = Get-Tree $p
            $limit = $Now.AddHours(-$ClaudeMinAgeHours)
            $young = @($t.files.ToArray() + $t.dirs.ToArray() | Where-Object { $_.LastWriteTime -ge $limit -or $_.CreationTime -ge $limit })
            if ($young.Count -or $it.LastWriteTime -ge $limit -or $it.CreationTime -ge $limit) { Add-Skip $G $p "changed after the plan (newer than $ClaudeMinAgeHours h) at deletion time: not deleted"; return }
            $open = @($t.files | Where-Object { $_.Name -match '\.(db|sqlite|sqlite3)(-wal|-shm|-journal)?$' -and (Test-InUse $_.FullName) })
            if ($open.Count) { Add-Skip $G $p "database file in use ($($open[0].Name)) at deletion time: not deleted"; return }
            $tt = Get-TranscriptTime $C.session_id
            if ($null -ne $tt -and $tt -ge $limit) { Add-Skip $G $p "session transcript written $($tt.ToString('s')) at deletion time: not deleted"; return }
        }
        if ($C.Contains("tmp_entry")) {
            # tmp: process command lines read again (same needles as Get-TmpGroup), age and open database files
            # checked again right before the deletion
            $Script:ProcLines = $null
            $procs = Get-ProcLines
            if ($null -eq $procs) { Add-Skip $G $p "process list unreadable at deletion time: not deleted"; return }
            $needles = @($p.ToLowerInvariant())
            if ($p -match '^([A-Za-z]):\\(.*)$') { $needles += ("\" + $Matches[1] + "\" + $Matches[2]).ToLowerInvariant() }
            $users = @($procs | Where-Object { $q = $_; @($needles | Where-Object { $q.text.Contains($_) }).Count -gt 0 } | ForEach-Object { $_.pid })
            if ($users.Count) { Add-Skip $G $p "used by running process(es) $($users -join ', ') at deletion time: not deleted"; return }
            $limit = $Now.AddHours(-$TmpMinAgeHours)
            $all = @($it)
            if ($it.PSIsContainer) { $t = Get-Tree $p; $all += $t.files.ToArray() + $t.dirs.ToArray() }
            $young = @($all | Where-Object { $_.LastWriteTime -ge $limit -or $_.CreationTime -ge $limit })
            if ($young.Count) { Add-Skip $G $p "changed after the plan (newer than $TmpMinAgeHours h) at deletion time: not deleted"; return }
            $open = @($all | Where-Object { -not $_.PSIsContainer -and $_.Name -match '\.(db|sqlite|sqlite3)(-wal|-shm|-journal)?$' -and (Test-InUse $_.FullName) })
            if ($open.Count) { Add-Skip $G $p "database file in use ($($open[0].Name)) at deletion time: not deleted"; return }
        }
        if ($it.PSIsContainer) {
            $t = Get-Tree $p
            if ($t.reparse.Count -or $t.errors.Count) { Add-TreeIssues $G $t; Add-Skip $G $p "reparse point / unreadable entry at deletion time: not deleted"; return }
            # 1.4.15: a folder written during this run (the folder itself or anything in it) is not the planned one
            $new = @(@($it) + $t.files.ToArray() + $t.dirs.ToArray() | Where-Object { $_.LastWriteTime -ge $Now } | Select-Object -First 1)
            if ($new.Count) { Add-Skip $G $p "changed after the plan ($($new[0].FullName) written at or after the start of this run): not deleted"; return }
            $sz = Get-Sum $t.files
        } else { $sz = $it.Length }
        # 1.4.15: a .sha256 / config-* companion goes only when its main zip is gone (deleted before, in this group)
        if ($C.Contains("companion_of") -and -not (Test-MainZipGone $C.companion_of)) { Add-Skip $G $p "main zip not deleted: companion kept"; return }
        # fail-closed: no intent line in the items log -> not deleted
        if (-not (Write-ItemLine $G $p $C.kind $sz "intent" "deleting" "planned: $($C.reason)")) {
            [void]$G.errors.Add("${p}: items log intent line not written ($Script:ItemsLogError): not deleted"); return
        }
        try { Remove-Item -LiteralPath $p -Recurse -Force -Confirm:$false }
        catch {
            [void]$G.errors.Add("${p}: $($_.Exception.Message)")
            [void](Write-ItemLine $G $p $C.kind $sz "result" "error" "$($_.Exception.Message)")
            return
        }
        $C["deleted"] = $true
        $G.deleted_count += 1
        $G.deleted_bytes += $C.bytes
        if (-not (Write-ItemLine $G $p $C.kind $sz "result" "deleted" "")) { [void]$G.errors.Add("${p}: deleted, items log result line not written ($Script:ItemsLogError)") }
    } catch { [void]$G.errors.Add("${p}: $($_.Exception.Message)") }
}

function Invoke-LogArchive($G) {
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    foreach ($grp in @($G.candidates | Group-Object { $_.archive })) {
        $zip = $grp.Name
        $rp = Get-ReparseInChain $zip
        if ($rp) {
            [void]$G.errors.Add("${zip}: refused, reparse point in path ($rp): nothing archived or deleted")
            [void](Write-ItemLine $G $zip "archive" 0 "result" "blocked" "reparse point in path ($rp): nothing archived or deleted"); continue
        }
        try {
            $names = @{}
            if (Test-Path -LiteralPath $zip) {
                $r = [IO.Compression.ZipFile]::OpenRead($zip)
                try { foreach ($e in $r.Entries) { $names[$e.FullName] = $true } } finally { $r.Dispose() }
            }
            $todo = @()
            foreach ($c in $grp.Group) {
                if (Test-InUse $c.path) { Add-Skip $G $c.path "file in use at archive time: not touched"; continue }
                $leaf = Split-Path $c.path -Leaf
                $entry = $leaf; $n = 1
                while ($names.ContainsKey($entry)) { $entry = "$leaf.$n"; $n += 1 }
                $names[$entry] = $true
                $todo += [pscustomobject]@{ c = $c; entry = $entry }
            }
            if ($todo.Count -eq 0) { continue }
            $mode = if (Test-Path -LiteralPath $zip) { [IO.Compression.ZipArchiveMode]::Update } else { [IO.Compression.ZipArchiveMode]::Create }
            $w = [IO.Compression.ZipFile]::Open($zip, $mode)
            try {
                foreach ($x in $todo) {
                    [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($w, $x.c.path, $x.entry, [IO.Compression.CompressionLevel]::Optimal)
                }
            } finally { $w.Dispose() }
            $r = [IO.Compression.ZipFile]::OpenRead($zip)
            $len = @{}
            try { foreach ($e in $r.Entries) { $len[$e.FullName] = $e.Length } } finally { $r.Dispose() }
            $ok = @($todo | Where-Object { $len.ContainsKey($_.entry) -and $len[$_.entry] -eq $_.c.bytes }).Count
            if (-not (Write-ItemLine $G $zip "archive" (Get-Item -LiteralPath $zip -Force).Length "result" "archived" "$($todo.Count) file(s) added, $ok verified")) {
                [void]$G.errors.Add("${zip}: archived, items log line not written ($Script:ItemsLogError)")
            }
            foreach ($x in $todo) {
                if ($len.ContainsKey($x.entry) -and $len[$x.entry] -eq $x.c.bytes) { $x.c["archived_as"] = $x.entry; Remove-Candidate $G $x.c }
                else { [void]$G.errors.Add("$($x.c.path): not verified in $zip, not deleted") }
            }
        } catch {
            [void]$G.errors.Add("${zip}: $($_.Exception.Message)")
            [void](Write-ItemLine $G $zip "archive" 0 "result" "error" "$($_.Exception.Message)")
        }
    }
}

function Invoke-DistApply($G) {
    if (-not $IncludeDist) { return }
    # keep list: prune-artifacts.ps1 deletes its own plan, so it never runs while the list is not usable or one of its
    # plan entries is kept (checked again here, right before)
    try { $kb = @($G.candidates | Where-Object { Test-KeepListBlocked $G $_.path }) }
    catch { [void]$G.errors.Add("prune-artifacts.ps1 -Apply not run: keep list check failed: $($_.Exception.Message)"); return }
    if (-not $KeepMaster.ok -or $G.Contains("keep_list_blocked") -or $kb.Count) {
        [void]$G.errors.Add("prune-artifacts.ps1 -Apply not run: KEEP_LIST $(if ($KeepMaster.ok) { 'keeps an entry of its plan' } else { 'not usable' })"); return
    }
    $prune = Join-Path $ProjectRoot "scripts\prune-artifacts.ps1"
    foreach ($r in @((Join-Path $ProjectRoot "dist"), (Join-Path $ProjectRoot "release"))) {
        # checked again right before the deletion (see Get-DistGroup)
        $rp = Get-ReparseInChain $r
        $t = if (-not $rp -and (Test-Path -LiteralPath $r -PathType Container)) { Get-Tree $r } else { $null }
        if ($rp -or ($null -ne $t -and ($t.reparse.Count -or $t.errors.Count))) {
            [void]$G.errors.Add("${r}: reparse point / unreadable entry at deletion time: prune-artifacts.ps1 -Apply not run"); return
        }
    }
    $p = @{ Apply = $true }
    $pk = @(@($DistKeep) + @(if ($Inst.ok) { $Inst.keep }) | Sort-Object -Unique)    # + current / previous (08/11)
    if ($pk.Count) { $p["Keep"] = $pk }
    # 1.4.15 (H1): prune-artifacts.ps1 -Apply deletes the plan it computes again, so its dry run (same -Keep) right
    # before must list exactly the planned candidates that still exist (dist_versions may have deleted some of them)
    $expect = @{}
    foreach ($c in $G.candidates) { if (Test-Path -LiteralPath $c.path) { $expect[(Get-LongPath $c.path).ToLowerInvariant()] = $c } }
    $dry = Get-PruneDeletePaths $prune $pk
    if (-not $dry.ok) { [void]$G.errors.Add("prune-artifacts.ps1 -Apply not run: its dry run cannot be compared with the plan ($($dry.error))"); return }
    $extra = @($dry.paths | Where-Object { -not $expect.ContainsKey($_) })
    $miss = @($expect.Keys | Where-Object { $dry.paths -notcontains $_ })
    $G["apply_check"] = [ordered]@{ planned_existing = $expect.Count; dry_run_delete = $dry.paths.Count; not_planned = $extra; planned_not_listed = $miss }
    if ($extra.Count -or $miss.Count) {
        [void]$G.errors.Add("prune-artifacts.ps1 -Apply not run: its dry run differs from the plan (not planned: $($extra -join ', '); planned, not listed: $($miss -join ', '))"); return
    }
    $before = Get-DistEntries
    # items log: start / end of the prune-artifacts.ps1 -Apply call (fail-closed: no start line -> not run), then one
    # result line per planned entry (gone or still there); the start line lists the planned entries it is about to delete
    if (-not (Add-ItemsLine ([ordered]@{ event = "prune_start"; group = $G.group; keep = @($pk); planned_existing = $expect.Count
                                         entries = @($expect.Keys | Sort-Object); plan_hash = $Script:PlanHashNow; mode = $Script:mode }))) {
        [void]$G.errors.Add("prune-artifacts.ps1 -Apply not run: items log line not written ($Script:ItemsLogError)"); return
    }
    try {
        $out = @(& $prune @p *>&1 | ForEach-Object { "$_" })
        $G["apply_output"] = $out
        if (-not (Add-ItemsLine ([ordered]@{ event = "prune_end"; group = $G.group; ok = $true; output_lines = $out.Count }))) {
            [void]$G.errors.Add("prune-artifacts.ps1 -Apply: ran, items log prune_end line not written ($Script:ItemsLogError)")
        }
        foreach ($c in $G.candidates) {
            $k = (Get-LongPath $c.path).ToLowerInvariant()
            if ($expect.ContainsKey($k) -and -not (Test-Path -LiteralPath $c.path)) { $c["deleted"] = $true; $G.deleted_count += 1; $G.deleted_bytes += $c.bytes }
        }
    } catch {
        [void]$G.errors.Add("prune-artifacts.ps1 -Apply: $($_.Exception.Message)")
        if (-not (Add-ItemsLine ([ordered]@{ event = "prune_end"; group = $G.group; ok = $false; error = "$($_.Exception.Message)" }))) {
            [void]$G.errors.Add("prune-artifacts.ps1 -Apply: items log prune_end line not written ($Script:ItemsLogError)")
        }
    }
    foreach ($c in $G.candidates) {
        if ($c.Contains("deleted") -and $c.deleted) { $a = "deleted"; $r = "gone after prune-artifacts.ps1 -Apply" }
        elseif (Test-Path -LiteralPath $c.path) { $a = "not_deleted"; $r = "still there after prune-artifacts.ps1 -Apply" }
        else { $a = "skipped"; $r = "gone before prune-artifacts.ps1 -Apply ran" }
        if (-not (Write-ItemLine $G $c.path $c.kind $c.bytes "result" $a $r)) { [void]$G.errors.Add("$($c.path): $a, items log result line not written ($Script:ItemsLogError)") }
    }
    # anything under dist\ / release\ gone that the plan did not list -> error (exit 1)
    $after = @{}
    foreach ($e in (Get-DistEntries)) { $after[$e] = $true }
    foreach ($e in $before) {
        if (-not $after.ContainsKey($e) -and -not $expect.ContainsKey($e)) { [void]$G.errors.Add("${e}: disappeared while prune-artifacts.ps1 -Apply ran, not in the plan") }
    }
}

function Get-PruneDeletePaths([string]$Prune, $Keep) {
    # DELETE rows of a prune-artifacts.ps1 dry run (lower-case long paths); .ok = $false when its output cannot be read
    # completely: an exception, a DELETE row in another format, or no final "Dry run: nothing deleted." line
    $r = [ordered]@{ ok = $false; paths = @(); error = "" }
    $p = @{}
    if (@($Keep).Count) { $p["Keep"] = @($Keep) }
    try { $out = @(& $Prune @p *>&1 | ForEach-Object { "$_" }) }
    catch { $r.error = "dry run failed: $($_.Exception.Message)"; return $r }
    $paths = @()
    foreach ($line in $out) {
        if ($line -notmatch '^DELETE\b') { continue }
        if ($line -notmatch '^DELETE\s+\S+ MB  (.+?)  - (.*)$') { $r.error = "DELETE row not understood: $line"; return $r }
        $paths += (Get-LongPath (Join-Path $ProjectRoot $Matches[1])).ToLowerInvariant()
    }
    if (-not @($out | Where-Object { $_.StartsWith("Dry run: nothing deleted.") }).Count) { $r.error = "no 'Dry run: nothing deleted.' line (output incomplete)"; return $r }
    $r.paths = @($paths | Sort-Object -Unique)
    $r.ok = $true
    return $r
}

function Get-DistEntries {
    # top-level entries of dist\ and release\ (prune-artifacts.ps1 deletes only these), lower-case long paths
    $res = @()
    foreach ($r in @((Join-Path $ProjectRoot "dist"), (Join-Path $ProjectRoot "release"))) {
        if (Test-Path -LiteralPath $r -PathType Container) {
            $res += @(Get-ChildItem -LiteralPath $r -Force | ForEach-Object { (Get-LongPath $_.FullName).ToLowerInvariant() })
        }
    }
    return $res
}

function Send-KeepListNotice {
    # ONE notice per -Apply run with an unusable keep list: toast + phone through scripts\ops\runner\notify.py (status
    # text only, no path); python = <project>\.venv; not found -> recorded in the report, never raised. Sent only when
    # notify.py exits 0; a failed notice is logged (notice_status = failed) and tried again by the next -Apply run
    $ErrorActionPreference = "Continue"           # notify.py may write to stderr; only its exit code matters here
    $KeepMaster.notice_status = "failed"
    $py = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
    $nf = @((Join-Path $PSScriptRoot "runner\notify.py"), (Join-Path $ProjectRoot "scripts\ops\runner\notify.py")) |
          Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
    if (-not (Test-Path -LiteralPath $py -PathType Leaf) -or -not $nf) { $KeepMaster.notify_note = "notice not sent: python or runner\notify.py not found"; return }
    try {
        & $py $nf "Bo don dung: KEEP_LIST loi" "don_dep_dinh_ky.ps1 -Apply: keep_list thieu / rong / co dong loi. Khong xoa gi (fail-closed). Xem logs\don_dep." --priority high 2>&1 | Out-Null
        $rc = $LASTEXITCODE
        if ($rc -eq 0) { $KeepMaster.notified = $true; $KeepMaster.notice_status = "sent" }
        $KeepMaster.notify_note = if ($rc -eq 0) { "notify.py exit code 0" } else { "notice not sent: notify.py exit code $rc" }
    } catch { $KeepMaster.notify_note = "notice not sent: $($_.Exception.GetType().Name)" }
}

# ------------------------------------------------------------------ plan lock (1.4.15, owner 19/11/2026)
function Get-SortedText($Items) {
    # lower case (invariant), ordinal sort (never culture dependent), one line per item
    $l = New-Object System.Collections.Generic.List[string]
    foreach ($i in @($Items)) { if ($null -ne $i) { $l.Add("$i".ToLowerInvariant()) } }
    $l.Sort([StringComparer]::Ordinal)
    return , $l
}

function Get-PlanText($Results) {
    # canonical plan text (PLAN_HASH): run options, group status, every candidate and every keep list block; no size,
    # no time; paths lower case with \ ; LF line ends and a final LF
    $kl = @(Get-KeepForms ([IO.Path]::GetFullPath($KeepListMaster)))
    $t = New-Object System.Collections.Generic.List[string]
    $t.Add("v=1")
    $t.Add("groups=" + ((Get-SortedText $Selected) -join ','))
    $t.Add("include_dist=" + $(if ($IncludeDist) { "1" } else { "0" }))
    $t.Add("dist_keep=" + ((Get-SortedText $DistKeep) -join ','))
    $t.Add("tmp_keep=" + ((Get-SortedText $TmpKeep) -join ','))
    $t.Add("claude_keep=" + ((Get-SortedText $ClaudeKeep) -join ','))
    $t.Add("tmp_min_age_hours=$TmpMinAgeHours")
    $t.Add("claude_min_age_hours=$ClaudeMinAgeHours")
    $t.Add("project_root=" + $ProjectRoot.ToLowerInvariant())
    $t.Add("tmp_root=" + $TmpRoot.ToLowerInvariant())
    $t.Add("keep_list=" + $kl[$kl.Count - 1].ToLowerInvariant())
    $rows = New-Object System.Collections.Generic.List[string]
    foreach ($g in $Results) {
        $st = if ($g.errors.Count -and $g.status -eq "ok") { "error" } else { $g.status }    # as the report shows it
        $t.Add("group|$($g.group)|$st".ToLowerInvariant())
        foreach ($c in $g.candidates) {
            $r = "$($g.group)|$($c.kind)|$($c.path.Replace('/', '\'))"
            if ($c.Contains("archive")) { $r += "|$($c.archive.Replace('/', '\'))" }
            $rows.Add("C|" + $r.ToLowerInvariant())
        }
    }
    foreach ($b in $Script:KeepBlocked) { $rows.Add("B|" + "$($b.group)|$($b.path.Replace('/', '\'))|$($b.entry)".ToLowerInvariant()) }
    $rows.Sort([StringComparer]::Ordinal)
    foreach ($r in $rows) { $t.Add($r) }
    return ($t -join "`n") + "`n"
}

# ------------------------------------------------------------------ main
$mode = if ($Apply) { "APPLY" } else { "DRY_RUN" }
$stamp = $Now.ToString("yyyyMMdd-HHmmss")
$outDir = Join-Path $ProjectRoot "logs\don_dep"
$report = [ordered]@{ tool = "scripts\ops\don_dep_dinh_ky.ps1"; mode = $mode; started_at = $Now.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
                      local_time = $Now.ToString("s"); project_root = $ProjectRoot; include_dist = [bool]$IncludeDist
                      dist_keep = @($DistKeep); tmp_root = $(if ($TmpRoot) { $TmpRoot } else { $null })
                      tmp_root_source = $TmpRootSource; tmp_root_warning = $TmpRootWarn; groups_selected = @($Selected)
                      tmp_min_age_hours = $TmpMinAgeHours; tmp_keep = @($TmpKeep); claude_temp_root = $ClaudeRoot
                      claude_keep = @($ClaudeKeep); claude_min_age_hours = $ClaudeMinAgeHours
                      data_dir = $DataDir; storage_note = $Storage.note; current_version = $Inst.current
                      previous_version = $Inst.previous; install_note = $Inst.note; groups = @(); totals = $null
                      kept_uncertain = @(); worktrees = @(); errors = @(); exit_code = 0 }
$results = @()
# dist_versions before dist: its own deletions first, prune-artifacts.ps1 (-IncludeDist) afterwards
$fns = [ordered]@{ "Get-BackupGroup" = "backups"; "Get-ExportGroup" = "exports"; "Get-LogGroup" = "logs"; "Get-TmpGroup" = "tmp"
                   "Get-DeployTempGroup" = "deploy_temp"; "Get-ReportGroup" = "reports"; "Get-InstallGroup" = "installs"
                   "Get-DistVersionGroup" = "dist_versions"; "Get-DistGroup" = "dist"; "Get-ClaudeTempGroup" = "claude_temp" }
foreach ($fn in @($fns.Keys)) {
    if ($Selected -notcontains $fns[$fn]) { continue }       # -Groups: the other groups are not computed at all
    try { $results += , (& $fn) }
    catch {
        $gname = $fns[$fn]
        $g = New-Group $gname @()
        $g.status = "error"; [void]$g.errors.Add("line $($_.InvocationInfo.ScriptLineNumber): $($_.Exception.Message) $($_.ScriptStackTrace)")
        $results += , $g
    }
}
# 1.4.15 plan lock: hash of the plan just computed, compared BEFORE anything is archived or deleted
$PlanBytes = (New-Object Text.UTF8Encoding $false).GetBytes((Get-PlanText $results))
$PlanHashNow = Get-Sha256Hex $PlanBytes
$Refused = @()
$gate = if (-not $Apply) { "DRY_RUN" } elseif (-not $KeepMaster.ok) { "KEEP_LIST_NOT_USABLE" } else { "MATCHED" }
if ($gate -eq "MATCHED") {
    # keep list not usable: the fail-closed behaviour of 18/11 stays (every candidate blocked, exit 1, notice)
    $hexRe = '^[0-9a-fA-F]{64}$'
    $ph = $PlanHash.Trim().ToLowerInvariant(); $kh = $KeepListHash.Trim().ToLowerInvariant()
    if (-not $ph) { $Refused += "-PlanHash missing: run without -Apply, check the plan, then pass its PLAN_HASH" }
    elseif ($ph -notmatch $hexRe) { $Refused += "-PlanHash is not a SHA-256 (64 hex digits): $PlanHash" }
    if (-not $kh) { $Refused += "-KeepListHash missing: pass the KEEP_LIST_SHA256 of the plan" }
    elseif ($kh -notmatch $hexRe) { $Refused += "-KeepListHash is not a SHA-256 (64 hex digits): $KeepListHash" }
    if ($kh -match $hexRe -and $kh -ne $KeepMaster.sha256) { $Refused += "keep_list changed after the plan (KEEP_LIST_SHA256 now $($KeepMaster.sha256), -KeepListHash $kh)" }
    if ($ph -match $hexRe -and $ph -ne $PlanHashNow) { $Refused += "plan changed (PLAN_HASH now $PlanHashNow, -PlanHash $ph): run the dry run again and check it" }
    if ($Refused.Count) {
        $gate = "REFUSED"
        $mode = "APPLY_REFUSED"
        $report.mode = $mode
        foreach ($r in $Refused) { Write-Host "APPLY REFUSED: $r" -ForegroundColor Red }
        Write-Host "Nothing deleted (exit 2)." -ForegroundColor Red
    }
}
$report["plan_hash"] = $PlanHashNow
$report["apply_gate"] = $gate
if ($Refused.Count) { $report["apply_refused_reasons"] = @($Refused) }
$ApplyStopped = ""
$ItemsLogFailed = $false
if ($Apply -and -not $Refused.Count) {
    # 1.4.15 items log: created first; not writable -> nothing archived or deleted, exit 1
    $Script:ItemsLog = Join-Path $outDir "don_dep-$stamp.items.jsonl"
    $report["items_log"] = $Script:ItemsLog
    try { New-Item -ItemType Directory -Force -Path $outDir | Out-Null } catch { $Script:ItemsLogError = $_.Exception.Message }
    $started = (Test-Path -LiteralPath $outDir -PathType Container) -and
               (Add-ItemsLine ([ordered]@{ event = "start"; plan_hash = $PlanHashNow; keep_list_sha256 = $KeepMaster.sha256; groups = @($Selected); mode = $mode }))
    if (-not $started) {
        $ItemsLogFailed = $true
        $ApplyStopped = "items log $($Script:ItemsLog) cannot be written ($Script:ItemsLogError): nothing archived or deleted"
        $Script:ItemsLog = $null
    }
}
if ($Apply -and -not $Refused.Count -and -not $ItemsLogFailed) {
    foreach ($g in $results) {
        if ($g.status -ne "ok") { continue }
        $g["applied"] = $true
        # 1.4.15 (S-a): an unexpected error stops every further deletion (this group and the next ones); the reports
        # are still written below (what was deleted before is listed), exit 1
        try {
            if ($g.group -eq "logs") { Invoke-LogArchive $g }
            elseif ($g.group -eq "dist") { Invoke-DistApply $g }
            else { foreach ($c in @($g.candidates)) { Remove-Candidate $g $c } }
        } catch {
            $g.status = "error"
            [void]$g.errors.Add("apply stopped, line $($_.InvocationInfo.ScriptLineNumber): $($_.Exception.Message)")
            $ApplyStopped = "unexpected error in group $($g.group): nothing more archived or deleted"
            break
        }
    }
    # every candidate without a result line yet (group not applied, apply stopped, not archived, dist without -IncludeDist)
    foreach ($g in $results) {
        foreach ($c in @($g.candidates)) {
            if ($Script:ItemsLogged.ContainsKey("$($g.group)|$($c.path)".ToLowerInvariant())) { continue }
            $a, $r = Get-ItemReason $g $c
            if (-not $r) {
                $r = if ($ApplyStopped) { "apply stopped ($ApplyStopped)" }
                     elseif (-not $g.Contains("applied")) { "group not applied (status $($g.status))" }
                     elseif ($g.group -eq "dist" -and -not $IncludeDist) { "dist: deleted only with -IncludeDist" }
                     elseif ($g.errors.Count) { "error in the group: $($g.errors[$g.errors.Count - 1])" }
                     else { "no reason recorded" }
            }
            [void](Write-ItemLine $g $c.path $c.kind $c.bytes "result" $a $r)
        }
    }
}
if ($ApplyStopped) { $report["apply_stopped"] = $ApplyStopped; Write-Host "APPLY STOPPED: $ApplyStopped" -ForegroundColor Red }
$tot = [ordered]@{ before_bytes = 0L; candidate_count = 0; candidate_bytes = 0L; after_bytes = 0L; deleted_count = 0; deleted_bytes = 0L
                   kept_uncertain_count = 0; kept_uncertain_bytes = 0L }
$uncertain = New-Object System.Collections.ArrayList
foreach ($g in $results) {
    if ($Apply) { $g.after_bytes = $g.before_bytes - $g.deleted_bytes }
    elseif ($g.group -eq "dist" -and -not $IncludeDist) { $g.after_bytes = $g.before_bytes }
    else { $g.after_bytes = $g.before_bytes - $g.candidate_bytes }
    if ($g.errors.Count -and $g.status -eq "ok") { $g.status = "error" }
    foreach ($u in $g.kept_uncertain) { [void]$uncertain.Add([ordered]@{ group = $g.group; path = $u.path; bytes = $u.bytes; reason = $u.reason }) }
    $tot.kept_uncertain_count += $g.kept_uncertain.Count
    foreach ($u in $g.kept_uncertain) { $tot.kept_uncertain_bytes += $u.bytes }
    # the prune-artifacts.ps1 plan overlaps dist_versions (same dist\ packages): only its deletions count in the totals
    $keys = if ($g.group -eq "dist") { @("deleted_count", "deleted_bytes") } else { @("before_bytes", "candidate_count", "candidate_bytes", "after_bytes", "deleted_count", "deleted_bytes") }
    foreach ($k in $keys) { $tot[$k] += $g[$k] }
}
$report.groups = $results
$report.totals = $tot
$report.kept_uncertain = $uncertain
try { $report.worktrees = Get-WorktreeInfo }
catch { $report.errors += "worktree info: $($_.Exception.Message)" }
$failed = @($results | Where-Object { $_.status -eq "error" }).Count -gt 0
if (-not $KeepMaster.ok) {
    $failed = $true                               # keep list not usable: nothing deleted, exit 1
    if ($Apply) { Send-KeepListNotice }           # once per run
}
$report["keep_list"] = [ordered]@{ file = $KeepMaster.file; ok = $KeepMaster.ok; entries = @($KeepMaster.entries).Count; error = $KeepMaster.error
                                   blocked_count = $Script:KeepBlocked.Count; blocked = $Script:KeepBlocked
                                   notified = $KeepMaster.notified; notify_note = $KeepMaster.notify_note
                                   notice_status = $KeepMaster.notice_status; sha256 = $KeepMaster.sha256 }
$planFile = Join-Path $outDir "don_dep-$stamp.plan.txt"
$report["plan_text_file"] = $planFile
if ($ItemsLogFailed) { $failed = $true }          # items log not writable: nothing deleted, exit 1
$exitCode = if ($Refused.Count) { 2 } elseif ($failed) { 1 } else { 0 }
if ($Script:ItemsLog) {
    $endOk = Add-ItemsLine ([ordered]@{ event = "end"; exit_code = $exitCode; deleted_count = $tot.deleted_count; deleted_bytes = $tot.deleted_bytes
                                        error_count = @($results | ForEach-Object { $_.errors.Count } | Measure-Object -Sum).Sum
                                        apply_stopped = $ApplyStopped; plan_hash = $PlanHashNow; mode = $mode })
    if (-not $endOk) { $report.errors += "items log end line not written ($Script:ItemsLogError)"; $exitCode = 1 }
}
$report.exit_code = $exitCode

$gb = { param($b) "{0:N3} GB" -f ($b / 1GB) }
$lines = @("Don dep dinh ky / periodic cleanup  mode=$mode  $($Now.ToString('s'))  project=$ProjectRoot  groups=$($Selected -join ',')")
$lines += "TMP_ROOT: $(if ($TmpRoot) { $TmpRoot } else { '(none)' }) (source: $TmpRootSource)$(if ($TmpRootWarn) { "  WARNING: $TmpRootWarn" })"
if (-not $Apply) { $lines += "DRY RUN: nothing deleted. To delete exactly these candidates: the same arguments + -Apply -PlanHash <PLAN_HASH> -KeepListHash <KEEP_LIST_SHA256> (dist only with -IncludeDist)." }
foreach ($r in $Refused) { $lines += "APPLY REFUSED: $r" }
if ($Refused.Count) { $lines += "APPLY REFUSED: nothing archived or deleted, exit 2." }
if ($ApplyStopped) { $lines += "APPLY STOPPED: $ApplyStopped, exit 1." }
foreach ($g in $results) {
    $lines += ("{0,-13} {1,-8} candidates {2,5}  {3,12}  before {4,12}  after {5,12}{6}  uncertain {7}  skipped {8}  errors {9}  {10}" -f
               $g.group, $g.status, $g.candidate_count, (& $gb $g.candidate_bytes), (& $gb $g.before_bytes), (& $gb $g.after_bytes),
               $(if ($g.after_is_projection) { "*" } else { " " }), $g.kept_uncertain.Count, $g.skipped.Count, $g.errors.Count, $g.note)
}
$lines += ("TOTAL         candidates {0,5}  {1,12}  before {2,12}  after {3,12}  deleted {4} ({5})  kept_uncertain {6} ({7})" -f
           $tot.candidate_count, (& $gb $tot.candidate_bytes), (& $gb $tot.before_bytes), (& $gb $tot.after_bytes), $tot.deleted_count,
           (& $gb $tot.deleted_bytes), $tot.kept_uncertain_count, (& $gb $tot.kept_uncertain_bytes))
if (-not $Apply) { $lines += "* after = projection if applied (logs: archives add their compressed size; dist = prune-artifacts.ps1 plan, not in the totals)" }
foreach ($u in $uncertain) { $lines += ("kept_uncertain  {0,-13} {1,12}  {2}  - {3}" -f $u.group, (& $gb $u.bytes), $u.path, $u.reason) }
# keep list (18/11): blocked entries next to the candidates (dist plan entries are not in the candidate total)
$lines += ("MUC BI KEEP_LIST CHAN / blocked by the keep list: {0}  |  {1}: {2}  |  keep list {3} ({4})" -f $Script:KeepBlocked.Count,
           $(if ($Apply) { "candidates" } else { "se xoa / to delete" }), $tot.candidate_count, $KeepMaster.file,
           $(if ($KeepMaster.ok) { "$(@($KeepMaster.entries).Count) entries" } else { "NOT USABLE" }))
foreach ($b in $Script:KeepBlocked) { $lines += ("KEEP_LIST  {0,-13} {1}  - {2}; entry '{3}' (keep list line {4})" -f $b.group, $b.path, $b.how, $b.entry, $b.line) }
# 1.4.15: companions of every backup zip candidate (deleted with it) and the .sha256 / config-* kept, with the reason
foreach ($g in @($results | Where-Object { $_.group -eq "backups" -and $_.Contains("companions") })) {
    $lines += "TEP DI KEM / companions (backups): zip candidates $(@($g.companions).Count), kept companions $($g.companions_kept.Count)"
    foreach ($z in @($g.companions)) {
        $cl = if (@($z.companions).Count) { (@($z.companions) | ForEach-Object { "$($_.name) ($($_.bytes) B)" }) -join ', ' } else { "none" }
        $note = if ($z.zip_is_candidate) { "" } else { "  (zip not a candidate: its companions stay at apply time)" }
        $lines += "companions  $($z.zip) ($(& $gb $z.zip_bytes)): $cl$note"
    }
    foreach ($k in $g.companions_kept) { $lines += "companion_kept  $($k.name) ($($k.bytes) B): kept - $($k.reason)" }
}
if ($report.Contains("items_log")) { $lines += "ITEMS_LOG: $($report.items_log)$(if ($ItemsLogFailed) { ' (NOT WRITABLE: nothing deleted)' })" }
if (-not $KeepMaster.ok) {
    $lines += "KEEP_LIST ERROR: $($KeepMaster.error). Fail-closed: nothing deleted, exit 1."
    if ($Apply) { $lines += "KEEP_LIST notice: $(if ($KeepMaster.notified) { 'da bao / sent once' } else { 'BAO THAT BAI / notify FAILED (next -Apply run tries again)' }) ($($KeepMaster.notify_note))" }
}
# plan lock (1.4.15): the two hashes -Apply must be given (the hashed text: the .plan.txt next to the report)
$lines += "PLAN_HASH: $PlanHashNow"
$lines += "KEEP_LIST_SHA256: $(if ($KeepMaster.sha256) { $KeepMaster.sha256 } else { '(keep list not read)' })"
if ($Apply) {
    # owner 08/11: every candidate of an APPLY run in the .txt, deleted or not (with the reason)
    foreach ($g in $results) {
        foreach ($c in @($g.candidates)) {
            if ($c.Contains("deleted") -and $c.deleted) { $lines += ("deleted {0} {1} {2}" -f $g.group, (& $gb $c.bytes), $c.path); continue }
            $why = $null
            $sk = @($g.skipped | Where-Object { $_.path -eq $c.path })
            if ($sk.Count) { $why = $sk[$sk.Count - 1].reason }
            if (-not $why) {
                $pre = @("$($c.path):")
                if ($c.Contains("archive")) { $pre += "$($c.archive):" }
                $er = @($g.errors | Where-Object { $e = "$_"; @($pre | Where-Object { $e.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }).Count -gt 0 })
                if ($er.Count) { $why = "error: $($er[$er.Count - 1])" }
            }
            if (-not $why) {
                $why = if ($Refused.Count) { "apply refused (plan / keep list hash), exit 2" }
                       elseif ($ApplyStopped -and $g.Contains("applied")) { "apply stopped in this group ($ApplyStopped)" }
                       elseif ($ApplyStopped -and $g.status -eq "ok") { "group not applied: apply stopped ($ApplyStopped)" }
                       elseif (-not $g.Contains("applied")) { "group not applied (status $($g.status))" }
                       elseif ($g.group -eq "dist" -and -not $IncludeDist) { "dist: deleted only with -IncludeDist" }
                       else { "no reason recorded" }
            }
            $lines += ("NOT deleted {0} {1} - {2}" -f $g.group, $c.path, $why)
        }
    }
}
foreach ($w in @($report.worktrees)) {
    if ($w.can_remove) { $lines += "worktree_can_remove  $($w.path)  (branch $($w.branch), version $($w.version))" }
    else { $lines += "worktree_kept  $($w.path)  ($($w.reason))" }
}
foreach ($e in @($report.errors)) { $lines += "error: $e" }
try {
    New-Item -ItemType Directory -Force -Path $outDir | Out-Null
    if ($Script:InstallHistory) {
        $h = [ordered]@{ note = "install times seen by scripts\ops\don_dep_dinh_ky.ps1 (backup retention: newest backup before each install)"
                         updated_at = $Now.ToString("s"); installs = $Script:InstallHistory }
        $h | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $HistFile -Encoding UTF8
    }
    [IO.File]::WriteAllBytes($planFile, $PlanBytes)          # exactly the bytes of PLAN_HASH
    $json = Join-Path $outDir "don_dep-$stamp.json"
    $report | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $json -Encoding UTF8
    $lines += "Report: $json"
    Set-Content -LiteralPath (Join-Path $outDir "don_dep-$stamp.txt") -Value $lines -Encoding UTF8
} catch {
    $lines += "Report NOT written: $($_.Exception.Message)"
    if ($exitCode -eq 0) { $exitCode = 1 }
}
foreach ($l in $lines) { Write-Host $l }
exit $exitCode
