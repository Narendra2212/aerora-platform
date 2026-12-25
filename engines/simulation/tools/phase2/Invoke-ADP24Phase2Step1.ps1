<#
.SYNOPSIS
    Aerora AD-P24 - Phase 2 Step 1 control plane: Preflight, Capture, Fix.

.DESCRIPTION
    Local Windows control plane -> AWS CLI -> SSM -> GPU worker. No SSH, no Docker.

    -Mode Preflight  Read-only. AWS identity, worker SSM status, Phase 1 checkpoint
                     verification (manifest vs object size), bucket versioning,
                     S3 simulation/ listing for the artifact inventory.

    -Mode Capture    Preflight + evidence capture + reproduction of the Step 1 failure
                     on the worker. Does NOT modify any source file. Pulls the
                     worker's Step 1 script into the repo if it is missing locally.
                     Writes only to a new S3 prefix automation/phase2_step1/capture/<id>/.

    -Mode Fix        Requires a Capture whose reproduced signature is the
                     CreateAttribute str-type defect. Applies the minimal patch on the
                     worker, reruns Step 1, validates, and publishes to
                     simulation/phase2/step1/<run_id>/ ONLY if validation passes.
                     Optional -Commit commits only the Step 1 paths on PASS.

    Every remote step: Base64 bash payload -> SSM AWS-RunShellScript -> real CommandId
    -> poll GetCommandInvocation -> full log pulled from S3 (SSM stdout truncates).
    SSM "Success" is never treated as engineering success; the remote status lines and
    the validator decide.

.EXAMPLE
    .\tools\phase2\Invoke-ADP24Phase2Step1.ps1 -Mode Preflight
    .\tools\phase2\Invoke-ADP24Phase2Step1.ps1 -Mode Capture
    .\tools\phase2\Invoke-ADP24Phase2Step1.ps1 -Mode Fix -CaptureId 20261007_101500 -Commit

.NOTES
    Simulation infrastructure only. Nothing here establishes flight readiness,
    sensor calibration, or physical performance.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('Preflight', 'Capture', 'Fix')]
    [string]$Mode,

    [string]$CaptureId,
    [string]$AwsProfile = 'aerora-adp24',
    [string]$Region = 'us-east-1',
    [string]$AccountId = '273709947018',
    [string]$Bucket = 'aerora-adp24-273709947018-us-east-1',
    [string]$InstanceId = 'i-049bfc8c905599866',
    [string]$RepoRoot,
    [string]$Phase1Prefix = 'simulation/phase1/adp24_phase1_20260930_095714/',
    [int]$CaptureTimeoutSec = 1800,
    [int]$FixTimeoutSec = 2700,
    [switch]$IncludeRelated,
    [switch]$Commit,
    [switch]$Force,
    [switch]$DryRun
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

if (-not $RepoRoot) { $RepoRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent }
$RepoRoot = (Resolve-Path $RepoRoot).Path
$ToolsDir = Join-Path $RepoRoot 'tools/phase2'
$ReportsRoot = Join-Path $RepoRoot 'reports/phase2_step1'
$LocalStep1 = Join-Path $RepoRoot 'simulation/isaac/scripts/phase2_step1_sensorized.py'
$LocalScene = Join-Path $RepoRoot 'simulation/isaac/scripts/adp24_scene.py'
$S3Root = "s3://$Bucket"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

# ----------------------------------------------------------------------------- output helpers

function Write-Section([string]$Title) {
    Write-Host ''
    Write-Host ('=' * 72) -ForegroundColor DarkCyan
    Write-Host " $Title" -ForegroundColor Cyan
    Write-Host ('=' * 72) -ForegroundColor DarkCyan
}
function Write-KV([string]$Key, $Value, [string]$Color = 'Gray') {
    Write-Host ("{0,-34} {1}" -f $Key, $Value) -ForegroundColor $Color
}
function Write-TextFile([string]$Path, [string]$Text) {
    $dir = Split-Path $Path -Parent
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    [System.IO.File]::WriteAllText($Path, $Text, $Utf8NoBom)
}
function Get-Sha256([string]$Path) {
    if (-not (Test-Path $Path)) { return $null }
    return (Get-FileHash -Algorithm SHA256 -Path $Path).Hash.ToLowerInvariant()
}
function Get-UtcStamp { return [DateTime]::UtcNow.ToString('yyyyMMdd_HHmmss') }

# ----------------------------------------------------------------------------- process / aws

function ConvertTo-ArgString([string[]]$Arguments) {
    $parts = foreach ($a in $Arguments) {
        if ($null -eq $a) { '""'; continue }
        if ($a -notmatch '[\s"]' -and $a.Length -gt 0) { $a; continue }
        $sb = New-Object System.Text.StringBuilder
        [void]$sb.Append('"')
        $bs = 0
        foreach ($ch in $a.ToCharArray()) {
            if ($ch -eq '\') { $bs++; continue }
            if ($ch -eq '"') { [void]$sb.Append('\' * ($bs * 2 + 1)); [void]$sb.Append('"'); $bs = 0; continue }
            if ($bs) { [void]$sb.Append('\' * $bs); $bs = 0 }
            [void]$sb.Append($ch)
        }
        if ($bs) { [void]$sb.Append('\' * ($bs * 2)) }
        [void]$sb.Append('"')
        $sb.ToString()
    }
    return ($parts -join ' ')
}

function Invoke-Aws {
    param([string[]]$Arguments, [switch]$AllowFail)
    $all = @('--profile', $AwsProfile, '--region', $Region) + $Arguments
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'aws'
    $psi.Arguments = ConvertTo-ArgString $all
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    $p = [System.Diagnostics.Process]::Start($psi)
    $outTask = $p.StandardOutput.ReadToEndAsync()
    $errTask = $p.StandardError.ReadToEndAsync()
    $p.WaitForExit()
    $res = [pscustomobject]@{ ExitCode = $p.ExitCode; StdOut = $outTask.Result; StdErr = $errTask.Result }
    if ($res.ExitCode -ne 0 -and -not $AllowFail) {
        throw ("aws {0} failed (exit {1}): {2}" -f ($Arguments -join ' '), $res.ExitCode, ($res.StdErr + $res.StdOut).Trim())
    }
    return $res
}

function Test-S3PrefixEmpty([string]$Uri) {
    $r = Invoke-Aws -Arguments @('s3', 'ls', $Uri, '--recursive') -AllowFail
    return [string]::IsNullOrWhiteSpace($r.StdOut)
}

function Get-KV([string]$Text, [string]$Key) {
    $m = [regex]::Matches($Text, "(?m)^$([regex]::Escape($Key))=(.*)$")
    if ($m.Count -eq 0) { return $null }
    return $m[$m.Count - 1].Groups[1].Value.Trim()
}

# ----------------------------------------------------------------------------- preflight

function Assert-Identity {
    Write-Section 'AWS IDENTITY'
    if ($AwsProfile -eq 'aws-admin') {
        throw 'Refusing to run with the aws-admin profile. Use the least-privilege aerora-adp24 profile.'
    }
    $id = (Invoke-Aws -Arguments @('sts', 'get-caller-identity', '--output', 'json')).StdOut | ConvertFrom-Json
    Write-KV 'Profile' $AwsProfile
    Write-KV 'Account' $id.Account
    Write-KV 'Arn' $id.Arn
    if ($id.Account -ne $AccountId) { throw "Wrong AWS account $($id.Account); expected $AccountId" }
    return $id
}

function Assert-WorkerOnline {
    Write-Section 'WORKER (SSM)'
    $r = Invoke-Aws -Arguments @('ssm', 'describe-instance-information', '--filters',
        "Key=InstanceIds,Values=$InstanceId", '--output', 'json')
    $info = ($r.StdOut | ConvertFrom-Json).InstanceInformationList
    if (-not $info -or @($info).Count -eq 0) { throw "Worker $InstanceId is not registered with SSM (stopped or agent down)." }
    $i = @($info)[0]
    Write-KV 'Instance' $InstanceId
    Write-KV 'PingStatus' $i.PingStatus
    Write-KV 'Platform' ("{0} {1}" -f $i.PlatformName, $i.PlatformVersion)
    Write-KV 'Agent' $i.AgentVersion
    if ($i.PingStatus -ne 'Online') { throw "Worker SSM PingStatus is $($i.PingStatus); start the worker first." }
    Write-Host 'Reminder: GPU worker time costs money. Stop it when this session is done.' -ForegroundColor Yellow
}

function Test-Phase1Checkpoint([string]$OutDir) {
    Write-Section 'PHASE 1 IMMUTABLE CHECKPOINT (read-only verification)'
    $uri = "$S3Root/$Phase1Prefix"
    $ls = Invoke-Aws -Arguments @('s3', 'ls', $uri, '--recursive') -AllowFail
    Write-Host $ls.StdOut.TrimEnd()
    $mf = Join-Path $OutDir 'phase1_manifest.json'
    Invoke-Aws -Arguments @('s3', 'cp', "${uri}manifest.json", $mf, '--only-show-errors') | Out-Null
    $m = Get-Content -Raw -Path $mf | ConvertFrom-Json
    foreach ($req in @('run_id', 'artifact', 'artifact_size_bytes', 'validated')) {
        if (-not ($m | Get-Member -Name $req)) { throw "Phase 1 manifest is missing required field '$req' ($mf)" }
    }
    $artifactKey = "$Phase1Prefix$($m.artifact)"
    $head = (Invoke-Aws -Arguments @('s3api', 'head-object', '--bucket', $Bucket, '--key', $artifactKey,
            '--output', 'json')).StdOut | ConvertFrom-Json
    $sizeOk = ([int64]$head.ContentLength -eq [int64]$m.artifact_size_bytes)
    $ver = (Invoke-Aws -Arguments @('s3api', 'get-bucket-versioning', '--bucket', $Bucket, '--output', 'json') -AllowFail).StdOut
    $verStatus = 'NOT ENABLED'
    if ($ver -and ($ver | ConvertFrom-Json | Get-Member -Name Status)) { $verStatus = ($ver | ConvertFrom-Json).Status }
    Write-KV 'run_id' $m.run_id
    Write-KV 'artifact' $m.artifact
    Write-KV 'manifest size_bytes' $m.artifact_size_bytes
    Write-KV 'S3 ContentLength' $head.ContentLength
    Write-KV 'size match' $sizeOk $(if ($sizeOk) { 'Green' } else { 'Red' })
    Write-KV 'manifest validated' $m.validated
    Write-KV 'bucket versioning' $verStatus $(if ($verStatus -eq 'Enabled') { 'Green' } else { 'Yellow' })
    if ($verStatus -ne 'Enabled') {
        Write-Host 'WARNING: immutability of baselines is convention only (no versioning/Object Lock).' -ForegroundColor Yellow
    }
    $result = [ordered]@{
        checked_utc = [DateTime]::UtcNow.ToString('o'); prefix = $uri; run_id = $m.run_id
        artifact = $m.artifact; manifest_size_bytes = $m.artifact_size_bytes
        s3_content_length = $head.ContentLength; s3_etag = $head.ETag; s3_last_modified = $head.LastModified
        size_match = $sizeOk; manifest_validated = $m.validated; bucket_versioning = $verStatus
        status = $(if ($sizeOk -and $m.validated) { 'PASS' } else { 'FAIL' })
    }
    Write-TextFile (Join-Path $OutDir 'phase1_check.json') ($result | ConvertTo-Json -Depth 5)
    if (-not $sizeOk) { throw 'Phase 1 checkpoint size does not match its manifest. Stop and investigate.' }

    $sim = Invoke-Aws -Arguments @('s3', 'ls', "$S3Root/simulation/", '--recursive') -AllowFail
    $man = Invoke-Aws -Arguments @('s3', 'ls', "$S3Root/manifests/", '--recursive') -AllowFail
    Write-TextFile (Join-Path $OutDir 's3_simulation_listing.txt') $sim.StdOut
    Write-TextFile (Join-Path $OutDir 's3_manifests_listing.txt') $man.StdOut
    Write-KV 'S3 simulation/ objects' (@($sim.StdOut -split "`n" | Where-Object { $_.Trim() }).Count)
    return $result
}

# ----------------------------------------------------------------------------- tools + ssm

function Publish-Tools {
    Write-Section 'STAGE TOOLS TO S3'
    $files = @('patch_createattribute.py', 'validate_phase2_step1.py', 'remote_capture.sh', 'remote_fix.sh')
    $stage = Join-Path ([System.IO.Path]::GetTempPath()) ("adp24_tools_" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $stage | Out-Null
    $hasher = [System.Security.Cryptography.SHA256]::Create()
    $all = New-Object System.Collections.Generic.List[byte]
    try {
        foreach ($f in $files) {
            $src = Join-Path $ToolsDir $f
            if (-not (Test-Path $src)) { throw "Missing tool: $src" }
            $text = [System.IO.File]::ReadAllText($src) -replace "`r`n", "`n"   # LF for bash/python
            [System.IO.File]::WriteAllText((Join-Path $stage $f), $text, $Utf8NoBom)
            $all.AddRange($Utf8NoBom.GetBytes($text))
        }
        $digest = -join ($hasher.ComputeHash($all.ToArray()) | ForEach-Object { $_.ToString('x2') })
        $toolsId = "$(Get-UtcStamp)_$($digest.Substring(0, 8))"
        $prefix = "$S3Root/automation/phase2_step1/tools/$toolsId/"
        if (-not (Test-S3PrefixEmpty $prefix)) { throw "Tools prefix already populated: $prefix" }
        if ($DryRun) { Write-KV 'DRY RUN: would upload to' $prefix; return $prefix }
        Invoke-Aws -Arguments @('s3', 'cp', $stage, $prefix, '--recursive', '--only-show-errors') | Out-Null
        Write-KV 'Tools prefix' $prefix
        Write-KV 'Tools digest' $digest
        return $prefix
    }
    finally { Remove-Item -Recurse -Force $stage -ErrorAction SilentlyContinue }
}

function ConvertTo-BashQuoted([string]$s) { return "'" + ($s -replace "'", "'\''") + "'" }

function Invoke-RemoteScript {
    param([string]$ToolsPrefix, [string]$ScriptName, [string[]]$ScriptArgs, [int]$TimeoutSec,
        [string]$RecordDir, [string]$Label)

    $quotedArgs = ($ScriptArgs | ForEach-Object { ConvertTo-BashQuoted $_ }) -join ' '
    $bash = @"
set -uo pipefail
export AWS_DEFAULT_REGION=$(ConvertTo-BashQuoted $Region)
T=`$(mktemp -d /tmp/adp24_ssm_XXXXXX)
if ! aws s3 cp $(ConvertTo-BashQuoted ($ToolsPrefix + $ScriptName)) "`$T/run.sh" --only-show-errors; then
    echo 'ADP24_BOOTSTRAP=TOOLS_DOWNLOAD_FAILED'; exit 10
fi
sed -i 's/\r`$//' "`$T/run.sh"
bash "`$T/run.sh" $quotedArgs
"@
    $bash = $bash -replace "`r`n", "`n"
    $b64 = [Convert]::ToBase64String($Utf8NoBom.GetBytes($bash))
    $payload = [ordered]@{
        InstanceIds    = @($InstanceId)
        DocumentName   = 'AWS-RunShellScript'
        Comment        = "AD-P24 $Label"
        TimeoutSeconds = 600
        Parameters     = [ordered]@{
            commands         = @("echo $b64 | base64 -d | bash")
            executionTimeout = @([string]$TimeoutSec)
        }
    }
    $payloadJson = $payload | ConvertTo-Json -Depth 6
    Write-TextFile (Join-Path $RecordDir "ssm_${Label}_payload.json") $payloadJson
    Write-TextFile (Join-Path $RecordDir "ssm_${Label}_bootstrap.sh") $bash

    if ($DryRun) {
        Write-Section "DRY RUN: $Label (not sent)"
        Write-Host $bash
        return $null
    }

    $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("adp24_ssm_" + [guid]::NewGuid().ToString('N') + '.json')
    Write-TextFile $tmp $payloadJson
    try {
        $fileUri = 'file://' + ($tmp -replace '\\', '/')
        $cid = (Invoke-Aws -Arguments @('ssm', 'send-command', '--cli-input-json', $fileUri,
                '--query', 'Command.CommandId', '--output', 'text')).StdOut.Trim()
    }
    finally { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }
    if ($cid -notmatch '^[0-9a-f-]{36}$') { throw "Unexpected CommandId from send-command: '$cid'" }
    Write-KV 'SSM CommandId' $cid 'Green'

    $deadline = (Get-Date).AddSeconds($TimeoutSec + 300)
    $terminal = @('Success', 'Failed', 'Cancelled', 'TimedOut', 'Undeliverable', 'Terminated')
    $inv = $null; $last = ''
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5
        $r = Invoke-Aws -Arguments @('ssm', 'get-command-invocation', '--command-id', $cid,
            '--instance-id', $InstanceId, '--output', 'json') -AllowFail
        if ($r.ExitCode -ne 0) {
            if ($r.StdErr -match 'InvocationDoesNotExist') { continue }
            throw "get-command-invocation failed: $($r.StdErr.Trim())"
        }
        $inv = $r.StdOut | ConvertFrom-Json
        if ($inv.Status -ne $last) { Write-KV 'SSM status' $inv.Status; $last = $inv.Status }
        if ($terminal -contains $inv.Status) { break }
    }
    if (-not $inv -or -not ($terminal -contains $inv.Status)) { throw "SSM command $cid did not reach a terminal state in time." }

    # Null-safe reads: get-command-invocation omits fields depending on state, and StrictMode makes a
    # missing property fatal. (It has NO RequestedDateTime - that bug crashed Capture on 2026-10-09.)
    $p = { param($o, $n) $x = $o.PSObject.Properties[$n]; if ($x) { $x.Value } else { $null } }
    $stdout = [string](& $p $inv 'StandardOutputContent')
    $record = [ordered]@{
        command_id = $cid; label = $Label; status = (& $p $inv 'Status'); response_code = (& $p $inv 'ResponseCode')
        started_utc = (& $p $inv 'ExecutionStartDateTime'); finished_utc = (& $p $inv 'ExecutionEndDateTime')
        stdout_truncated_by_ssm = ($stdout.Length -ge 24000)
        stdout = $stdout; stderr = [string](& $p $inv 'StandardErrorContent')
    }
    Write-TextFile (Join-Path $RecordDir "ssm_${Label}_result.json") ($record | ConvertTo-Json -Depth 4)
    Write-KV 'SSM final status' $inv.Status
    Write-KV 'SSM response code' $inv.ResponseCode
    Write-Host '(SSM Success is not engineering success; checking application-level status next.)' -ForegroundColor DarkGray
    return $inv
}

# ----------------------------------------------------------------------------- modes

function Invoke-Preflight([string]$OutDir) {
    New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
    Assert-Identity | Out-Null
    Assert-WorkerOnline
    return Test-Phase1Checkpoint $OutDir
}

function Invoke-Capture {
    $id = Get-UtcStamp
    $out = Join-Path $ReportsRoot "capture_$id"
    Invoke-Preflight $out | Out-Null
    $tools = Publish-Tools
    Write-Section "CAPTURE + REPRODUCE ON WORKER (capture id $id)"
    $inv = Invoke-RemoteScript -ToolsPrefix $tools -ScriptName 'remote_capture.sh' `
        -ScriptArgs @($id, $Bucket, $tools) -TimeoutSec $CaptureTimeoutSec -RecordDir $out -Label 'capture'
    if ($DryRun) { return }

    $s3p = "$S3Root/automation/phase2_step1/capture/$id/"
    Invoke-Aws -Arguments @('s3', 'cp', $s3p, $out, '--recursive', '--exclude', '*.tgz',
        '--exclude', 'repro_rundir/*.npy', '--exclude', 'repro_rundir/*.npz', '--exclude', 'repro_rundir/*.png',
        '--only-show-errors') -AllowFail | Out-Null
    $logPath = Join-Path $out 'remote_capture.log'
    $text = $inv.StandardOutputContent
    if (Test-Path $logPath) { $text = [System.IO.File]::ReadAllText($logPath) }

    $statusPath = Join-Path $out 'capture_status.json'
    if (-not (Test-Path $statusPath)) {
        Write-Host ($inv.StandardOutputContent + "`n" + $inv.StandardErrorContent)
        throw ("Capture did not produce capture_status.json. Remote status: {0}; abort reason: {1}" -f `
            (Get-KV $text 'ADP24_CAPTURE_STATUS'), (Get-KV $text 'ADP24_CAPTURE_ABORT_REASON'))
    }
    $st = Get-Content -Raw $statusPath | ConvertFrom-Json

    Write-Section 'CAPTURE RESULT'
    Write-KV 'Isaac VERSION file' $st.isaac_version_file
    Write-KV '--no-ros-env supported' $st.noros_supported
    Write-KV 'Step 1 sha256 (worker)' $st.step1_sha256
    Write-KV 'Repro exit code' ("{0}  (not evidence; Kit can exit 0 on traceback)" -f $st.repro_rc)
    $sigColor = 'Yellow'; if ($st.repro_signature -eq 'CREATEATTRIBUTE_STR_TYPE') { $sigColor = 'Green' }
    Write-KV 'Repro signature' $st.repro_signature $sigColor
    Write-KV 'Sensor sentinels' (($st.sentinels) -join ', ')
    Write-KV 'Scan status' $st.scan_status
    foreach ($s in @($st.scan_sites)) {
        Write-Host ("   line {0,-5} {1,-16} {2,-24} {3}" -f $s.line, $s.method, $s.action, $s.source_line)
    }
    $tb = Join-Path $out 'repro_traceback.txt'
    if (Test-Path $tb) { Write-Host '--- reproduced traceback (first 40 lines) ---'; Get-Content $tb -TotalCount 40 | Write-Host }

    Write-Section 'LOCAL SOURCE RECONCILIATION'
    $workerStep1 = Join-Path $out 'scripts/phase2_step1_sensorized.py'
    if (Test-Path $workerStep1) {
        if (-not (Test-Path $LocalStep1)) {
            Copy-Item $workerStep1 $LocalStep1
            Write-KV 'phase2_step1_sensorized.py' 'ADDED to repo from worker (was missing locally)' 'Green'
        }
        elseif ((Get-Sha256 $LocalStep1) -ne $st.step1_sha256) {
            Write-KV 'phase2_step1_sensorized.py' 'LOCAL DIFFERS FROM WORKER - not overwritten; review' 'Yellow'
        }
        else { Write-KV 'phase2_step1_sensorized.py' 'local == worker' 'Green' }
    }
    $workerScene = Join-Path $out 'scripts/adp24_scene.py'
    if (Test-Path $workerScene) {
        if ((Get-Sha256 $workerScene) -ne (Get-Sha256 $LocalScene)) {
            Write-KV 'adp24_scene.py' 'LOCAL != WORKER (local is pre-fix /World/AD-P24). Not overwritten.' 'Yellow'
            Write-Host "   Worker copy saved at: $workerScene" -ForegroundColor Yellow
            Write-Host '   Running bootstrap_adp24_realworld.ps1 now would push the stale local copy over the worker copy.' -ForegroundColor Yellow
        }
        else { Write-KV 'adp24_scene.py' 'local == worker' 'Green' }
    }

    Write-Section 'NEXT'
    if ($st.repro_signature -eq 'CREATEATTRIBUTE_STR_TYPE') {
        Write-Host 'Reproduced the known blocker. Review the proposed diff:' -ForegroundColor Green
        Write-Host "   $(Join-Path $out 'createattr_proposed.diff')"
        Write-Host 'Then apply, rerun and validate:'
        Write-Host "   .\tools\phase2\Invoke-ADP24Phase2Step1.ps1 -Mode Fix -CaptureId $id"
    }
    else {
        Write-Host "Reproduced signature is '$($st.repro_signature)', not the documented CreateAttribute defect." -ForegroundColor Yellow
        Write-Host 'Do not apply the CreateAttribute patch blindly. Inspect repro_traceback.txt first.' -ForegroundColor Yellow
    }
}

function Invoke-Fix {
    if (-not $CaptureId) { throw '-CaptureId is required for -Mode Fix (run -Mode Capture first).' }
    $capDir = Join-Path $ReportsRoot "capture_$CaptureId"
    $statusPath = Join-Path $capDir 'capture_status.json'
    if (-not (Test-Path $statusPath)) { throw "No capture_status.json at $statusPath" }
    $st = Get-Content -Raw $statusPath | ConvertFrom-Json
    $wouldWrap = @($st.scan_sites | Where-Object { $_.scope -eq 'primary' -and $_.action -eq 'would_wrap' }).Count
    if ($st.repro_signature -ne 'CREATEATTRIBUTE_STR_TYPE' -and -not $Force) {
        throw "Capture signature is '$($st.repro_signature)'. Refusing to patch (use -Force only with a documented reason)."
    }
    if ($wouldWrap -lt 1 -and -not $Force) { throw 'Capture scan found no CreateAttribute site to patch.' }

    $runId = "adp24_phase2_step1_$(Get-UtcStamp)"
    $out = Join-Path $ReportsRoot $runId
    New-Item -ItemType Directory -Path $out -Force | Out-Null
    Assert-Identity | Out-Null
    Assert-WorkerOnline

    $commit = 'UNKNOWN'
    try {
        $commit = (& git -C $RepoRoot rev-parse --short HEAD 2>$null).Trim()
        if ((& git -C $RepoRoot status --porcelain 2>$null)) { $commit = "$commit-dirty" }
    } catch { }
    Write-KV 'Run ID' $runId 'Green'
    Write-KV 'Git commit' $commit
    Write-KV 'Expected worker sha256' $st.step1_sha256
    Write-KV 'Sites to wrap' $wouldWrap

    $tools = Publish-Tools
    $rel = '0'; if ($IncludeRelated) { $rel = '1' }
    Write-Section "PATCH -> RUN -> VALIDATE ON WORKER ($runId)"
    $inv = Invoke-RemoteScript -ToolsPrefix $tools -ScriptName 'remote_fix.sh' `
        -ScriptArgs @($runId, $Bucket, $tools, $st.step1_sha256, $commit, $rel) `
        -TimeoutSec $FixTimeoutSec -RecordDir $out -Label 'fix'
    if ($DryRun) { return }

    Invoke-Aws -Arguments @('s3', 'cp', "$S3Root/automation/phase2_step1/runs/$runId/", $out, '--recursive',
        '--only-show-errors') -AllowFail | Out-Null
    $logPath = Join-Path $out 'remote_fix.log'
    $text = $inv.StandardOutputContent
    if (Test-Path $logPath) { $text = [System.IO.File]::ReadAllText($logPath) }
    $status = Get-KV $text 'ADP24_FIX_STATUS'
    if (-not $status) { $status = 'UNKNOWN' }

    $resultPrefix = "$S3Root/reports/phase2_step1/$runId/"
    if ($status -eq 'PASS') { $resultPrefix = "$S3Root/simulation/phase2/step1/$runId/" }
    Invoke-Aws -Arguments @('s3', 'cp', $resultPrefix, $out, '--recursive', '--exclude', 'artifact/*',
        '--exclude', 'rundir_small/*.usda', '--exclude', 'tools/*', '--only-show-errors') -AllowFail | Out-Null

    Write-Section 'RESULT'
    $color = 'Red'; if ($status -eq 'PASS') { $color = 'Green' }
    Write-KV 'ADP24_FIX_STATUS' $status $color
    Write-KV 'Validation' (Get-KV $text 'VALIDATION_STATUS')
    Write-KV 'Blocking checks' (Get-KV $text 'VALIDATION_BLOCKING')
    Write-KV 'Warnings' (Get-KV $text 'VALIDATION_WARNINGS')
    Write-KV 'S3 result prefix' $resultPrefix
    Write-KV 'Local evidence' $out
    foreach ($line in ($text -split "`n" | Where-Object { $_ -match '^CHECK ' })) { Write-Host "   $line" }

    # Mirror the worker's (now patched) script locally - only if local is the unmodified worker copy.
    $patched = Join-Path $out 'source/phase2_step1_sensorized.py'
    if (-not (Test-Path $patched)) { $patched = Join-Path $out 'phase2_step1_sensorized.patched.py' }
    if (Test-Path $patched) {
        $localSha = Get-Sha256 $LocalStep1
        if (-not $localSha -or $localSha -eq $st.step1_sha256) {
            Copy-Item $patched $LocalStep1 -Force
            Write-KV 'Local Step 1 script' 'updated to patched worker version' 'Green'
        }
        else {
            Copy-Item $patched ($LocalStep1 + '.worker_patched') -Force
            Write-KV 'Local Step 1 script' 'local has other edits; patched copy saved as .worker_patched' 'Yellow'
        }
    }

    if ($status -ne 'PASS') {
        Write-Host ''
        Write-Host 'Phase 2 Step 1 is NOT complete. Do not proceed to Step 2.' -ForegroundColor Red
        Write-Host 'Read validation/validation_report.md and run.log in the local evidence folder.' -ForegroundColor Red
        Write-Host ("Rollback on worker if needed: cp phase2_step1_sensorized.py.before_createattr_fix_{0} phase2_step1_sensorized.py" -f $runId)
        exit 1
    }

    Write-Host ''
    Write-Host 'Phase 2 Step 1 validation PASSED and artifact published to a new immutable prefix.' -ForegroundColor Green
    Write-Host 'Simulation artifact only: not evidence of flight readiness or sensor calibration.' -ForegroundColor Green
    Write-Host 'Remaining before Step 2: update reports/current_artifact_inventory.md status and commit.' -ForegroundColor Green

    if ($Commit) {
        Write-Section 'GIT COMMIT (Step 1 paths only)'
        $paths = @('simulation/isaac/scripts/phase2_step1_sensorized.py', 'tools/phase2',
            "reports/phase2_step1/$runId", "reports/phase2_step1/capture_$CaptureId",
            'reports/current_artifact_inventory.md')
        # git writes CRLF/LF notices to stderr; in Windows PowerShell 5.1 that is terminating under 'Stop'.
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            foreach ($p in $paths) { if (Test-Path (Join-Path $RepoRoot $p)) { & git -C $RepoRoot add -- $p 2>&1 | Out-Null } }
            & git -C $RepoRoot commit -m "Fix Phase 2 Step 1 CreateAttribute type resolution; validated run $runId" `
                -m "Minimal patch: Sdf.ValueTypeName resolution for Prim.CreateAttribute (pxr 0.25.11 / Isaac Sim 6.1.0)." `
                -m "Artifact: $resultPrefix (simulation artifact only)." 2>&1 | ForEach-Object { Write-Host "   $_" }
            if ($LASTEXITCODE -ne 0) { Write-Host 'git commit did not succeed; commit manually.' -ForegroundColor Yellow }
            & git -C $RepoRoot log --oneline -n 1 2>&1 | ForEach-Object { Write-Host "   $_" }
        }
        finally { $ErrorActionPreference = $prevEap }
    }
    else {
        Write-Host 'Commit not requested. Re-run with -Commit or commit the Step 1 paths manually.'
    }
}

# ----------------------------------------------------------------------------- main

Write-Section "AERORA AD-P24 PHASE 2 STEP 1 :: $Mode$(if ($DryRun) { ' (DRY RUN)' })"
Write-KV 'Repo' $RepoRoot
Write-KV 'Bucket' $Bucket
Write-KV 'Worker' $InstanceId
switch ($Mode) {
    'Preflight' { Invoke-Preflight (Join-Path $ReportsRoot "preflight_$(Get-UtcStamp)") | Out-Null }
    'Capture' { Invoke-Capture }
    'Fix' { Invoke-Fix }
}
