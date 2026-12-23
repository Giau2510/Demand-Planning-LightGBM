<#
.SYNOPSIS  Register the daily task "DemandForecastSongSong": every day it saves the official numbers (A) and the
           holiday-factor numbers (B) of the holiday windows (scripts\le\daily_ab_snapshot.py --all: snapshot of the
           day, then the actuals of the days that are over). Read-only on the data; writes only reports\le-tet\song-song.
           Triggers: daily 07:20 and daily 09:30 (the second run only matters when the first one exited 3 = official
           Excel not ready; a run that finds the day already done does nothing). Current Windows user, only when logged
           on, battery allowed, 2 h time limit, no parallel instance. Keep this file ASCII-only.
.PARAMETER Plan        Print the task definition, register / remove nothing.
.PARAMETER Unregister  Remove the task.
.PARAMETER Python      python.exe to run (default: <main working tree>\.venv\Scripts\python.exe; the main tree is
                       worked out from this file's place, a git worktree points back to its main folder; when that
                       file does not exist nothing is registered: pass -Python).
.PARAMETER Script      daily_ab_snapshot.py to run (default: the one next to this file).
.PARAMETER ExtraArgs   Extra arguments appended to the command (default: --all).
.EXAMPLE   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\le\register-song-song-task.ps1 -Plan
#>
param([switch]$Plan, [switch]$Unregister, [string]$Python = "",
      [string]$Script = "", [string]$ExtraArgs = "--all")
$ErrorActionPreference = "Stop"
$TaskName = "DemandForecastSongSong"

if ($Unregister) {
    if ($Plan) { Write-Host "Plan: remove scheduled task '$TaskName' (nothing changed)."; exit 0 }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Da go tac vu song song / parallel A-B task removed ('$TaskName')."
    exit 0
}

if (-not $Script) { $Script = Join-Path $PSScriptRoot "daily_ab_snapshot.py" }
if (-not $Python) {
    # <repo>\scripts\le -> <repo>; in a git worktree .git is a file "gitdir: <main>\.git\worktrees\<name>" -> <main>
    $root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    $gitPath = Join-Path $root ".git"
    if (Test-Path -LiteralPath $gitPath -PathType Leaf) {
        $m = [regex]::Match((Get-Content -LiteralPath $gitPath -Raw), "gitdir:\s*(.+)")
        if ($m.Success) {
            $gd = $m.Groups[1].Value.Trim().Replace("/", "\")
            if ((Split-Path -Leaf (Split-Path -Parent $gd)) -eq "worktrees") {
                $root = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $gd))
            }
        }
    }
    $Python = Join-Path $root ".venv\Scripts\python.exe"
}
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    Write-Host "python.exe not found: $Python - pass -Python <path to python.exe>. Nothing registered." -ForegroundColor Red
    exit 1
}
if (-not (Test-Path -LiteralPath $Script -PathType Leaf)) { Write-Host "Not found: $Script" -ForegroundColor Red; exit 1 }
$Script = (Resolve-Path -LiteralPath $Script).Path
$workDir = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $Script))
foreach ($base in @((Join-Path $env:LOCALAPPDATA "Programs\DemandForecast"), (Join-Path $env:LOCALAPPDATA "DemandForecast"))) {
    if (($Script + '\').StartsWith($base + '\', [StringComparison]::OrdinalIgnoreCase)) {
        Write-Host "Script is inside $base ($Script): pass -Script <source file>. Nothing registered." -ForegroundColor Red
        exit 2
    }
}

# one hidden PowerShell runs python and passes its exit code on (3 = not ready, run again later)
$ps = "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"
$cmd = "& '$Python' -X utf8 '$Script' $ExtraArgs; exit `$LASTEXITCODE"
$arg = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command `"$cmd`""
$user = "$env:USERDOMAIN\$env:USERNAME"
$desc = "Demand Forecasting holiday effect: daily A (official) / B (holiday factor) snapshot of the holiday windows, read only; output reports\le-tet\song-song"

if ($Plan) {
    Write-Host "Plan (nothing registered):"
    Write-Host "  Task name : $TaskName"
    Write-Host "  User      : $user (interactive, only when logged on)"
    Write-Host "  Triggers  : daily 07:20 and daily 09:30 (missed run starts when available)"
    Write-Host "  Action    : $ps $arg"
    Write-Host "  Work dir  : $workDir"
    Write-Host "  Settings  : time limit 2 h, battery allowed, no parallel instance"
    Write-Host "  Exit code : 0 = done, 3 = official Excel not ready (the 09:30 run retries), 2 = error"
    Write-Host "  Exists now: $([bool](Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue))"
    exit 0
}

$action = New-ScheduledTaskAction -Execute $ps -Argument $arg -WorkingDirectory $workDir
$triggers = @((New-ScheduledTaskTrigger -Daily -At "07:20"), (New-ScheduledTaskTrigger -Daily -At "09:30"))
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Principal $principal -Settings $settings `
    -Description $desc -Force | Out-Null
Write-Host "Da dang ky tac vu song song / task registered ('$TaskName', daily 07:20 + 09:30)."
exit 0
