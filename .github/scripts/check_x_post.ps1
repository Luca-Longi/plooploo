param([switch]$CheckOnly)

$ErrorActionPreference = 'Stop'
$repository = 'Luca-Longi/plooploo'

# Rotating Rome/Paris posting hours (must stay in sync with TARGET_HOURS_SCHEDULE in tweet_art.py).
$targetHours = @(15, 7, 17, 12, 18, 5, 16, 10, 16, 18, 8, 14, 15, 6, 13, 17, 11, 4)

$logDir = Join-Path $env:LOCALAPPDATA 'Plooploo'
$logPath = Join-Path $logDir 'x_posting_check.log'

function Write-CheckLog {
    param([string]$Message)
    try {
        if (-not (Test-Path $logDir)) {
            New-Item -ItemType Directory -Path $logDir -Force | Out-Null
        }
        $line = "[{0}] {1}" -f ([DateTimeOffset]::Now.ToString('yyyy-MM-dd HH:mm:ss zzz')), $Message
        Add-Content -Path $logPath -Value $line -Encoding UTF8
        # Keep the log file compact (last 300 lines).
        if ((Get-Item $logPath).Length -gt 65536) {
            $tail = Get-Content -Path $logPath -Tail 300
            Set-Content -Path $logPath -Value $tail -Encoding UTF8
        }
    } catch {
        # Never fail a posting check just because local logging failed.
    }
}

$gh = Join-Path $env:ProgramFiles 'GitHub CLI\gh.exe'
if (-not (Test-Path $gh)) {
    $cmd = Get-Command gh -ErrorAction SilentlyContinue
    if ($cmd) { $gh = $cmd.Source } else { throw "GitHub CLI (gh.exe) not found." }
}

# Read live state from GitHub so a stale local checkout cannot trigger yesterday's piece.
$rawLog = & $gh api "repos/$repository/contents/render_log.json" -H 'Accept: application/vnd.github.raw+json'
if ($LASTEXITCODE -ne 0) {
    Write-CheckLog "ERROR: Failed to fetch render_log.json from GitHub (exit $LASTEXITCODE)."
    exit $LASTEXITCODE
}

$render = ($rawLog -join "`n") | ConvertFrom-Json
$videoCount = [int]$render.video_count
$postedNumber = $render.last_tweeted
if ($postedNumber -is [pscustomobject]) { $postedNumber = [int]$postedNumber.video }

if ($postedNumber -eq $videoCount) {
    $msg = "Piece #$videoCount is already tweeted. No action needed."
    if ($CheckOnly) { Write-Output $msg }
    exit 0
}

$renderedAt = [DateTimeOffset]::Parse($render.last_render)
$nowUtc = [DateTimeOffset]::UtcNow
$expiresAtUtc = $renderedAt.ToUniversalTime().AddHours(24)

if ($nowUtc -ge $expiresAtUtc) {
    $msg = "Piece #$videoCount is more than 24 hours old. Skipping."
    Write-CheckLog $msg
    if ($CheckOnly) { Write-Output $msg }
    exit 0
}

# Compute the exact rotating target hour in Rome/Paris local time (CET/CEST).
$romeTz = [System.TimeZoneInfo]::FindSystemTimeZoneById('W. Europe Standard Time')
$renderedRome = [System.TimeZoneInfo]::ConvertTime($renderedAt, $romeTz)
$nowRome = [System.TimeZoneInfo]::ConvertTime($nowUtc, $romeTz)
$targetHour = $targetHours[$videoCount % $targetHours.Length]
$targetLocal = [DateTime]::new($renderedRome.Year, $renderedRome.Month, $renderedRome.Day, $targetHour, 0, 0, [DateTimeKind]::Unspecified)
$targetOffset = $romeTz.GetUtcOffset($targetLocal)
$targetAt = [DateTimeOffset]::new($targetLocal, $targetOffset)

if ($nowRome -lt $targetAt) {
    $msg = "Piece #$videoCount is scheduled for $($targetAt.ToString('yyyy-MM-dd HH:mm zzz')) (now $($nowRome.ToString('yyyy-MM-dd HH:mm zzz'))). Waiting."
    if ($CheckOnly) { Write-Output $msg }
    exit 0
}

# Avoid queuing overlapping dispatches if a Tweet Daily Render run is already active.
$runsRaw = & $gh api "repos/$repository/actions/workflows/tweet.yml/runs?per_page=5"
if ($LASTEXITCODE -eq 0 -and $runsRaw) {
    $runsObj = ($runsRaw -join "`n") | ConvertFrom-Json
    $activeRun = $runsObj.workflow_runs | Where-Object {
        $_.status -in @('queued', 'in_progress', 'waiting', 'requested', 'pending')
    } | Select-Object -First 1
    if ($activeRun) {
        $msg = "Piece #$videoCount is due, but workflow run $($activeRun.id) is already $($activeRun.status). Skipping dispatch."
        Write-CheckLog $msg
        if ($CheckOnly) { Write-Output $msg }
        exit 0
    }
}

if ($CheckOnly) {
    Write-Output "Piece #$videoCount is due (target $($targetAt.ToString('yyyy-MM-dd HH:mm zzz'))) and needs a workflow dispatch."
    exit 0
}

Write-CheckLog "Dispatching tweet.yml for due Piece #$videoCount (target $($targetAt.ToString('yyyy-MM-dd HH:mm zzz')))."
& $gh workflow run tweet.yml --repo $repository --ref main
$dispatchExit = $LASTEXITCODE
if ($dispatchExit -ne 0) {
    Write-CheckLog "ERROR: gh workflow run failed with exit code $dispatchExit."
}
exit $dispatchExit
