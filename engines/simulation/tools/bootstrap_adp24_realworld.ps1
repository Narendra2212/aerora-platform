#requires -Version 5.1
<#
===============================================================================
 Aerora Dynamics ??? AD-P24 REAL-WORLD BOOTSTRAP
 File: bootstrap_adp24_realworld.ps1
 Version: 1.0.0

 PURPOSE
 -------
 One-command bootstrap/orchestration for the AWS-first AD-P24 engineering
 environment.

 DESIGN
 ------
 Local Windows:
   PowerShell + AWS CLI + Git + Claude Code
       |
       v
 AWS SSM
       |
       v
 Dedicated GPU EC2 worker
   - Isaac Sim 6.1 native
   - ROS 2 Humble
   - Gazebo 6.x
   - NVIDIA GPU
       |
       +--> AD-P24 digital twin
       +--> deterministic simulation
       +--> synthetic-data smoke
       +--> S3 artifacts
       +--> TensorFlow GPU smoke

 IMPORTANT
 ---------
 - No Docker is used.
 - No SSH is used.
 - No local ROS/Gazebo/Isaac installation is required.
 - Existing AWS infrastructure is reused.
 - The script is idempotent for the resources it touches.
 - It does NOT claim aircraft flight readiness or regulatory approval.
 - It does NOT enable AI direct motor control or autonomous paint activation.
 - It does NOT modify/format the EC2 NVMe/LVM volume.

 RUN FROM
 --------
 C:\Aerora\AD-P24-AI

 COMMAND
 -------
 .\tools\bootstrap_adp24_realworld.ps1

 REQUIREMENTS
 ------------
 AWS CLI configured with profile: aerora-adp24
 Git available on PATH
 Internet access from the EC2 worker for AWS/S3 operations

===============================================================================
#>

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

# ---------------------------------------------------------------------------
# CONFIGURATION ??? based on the current AD-P24 infrastructure
# ---------------------------------------------------------------------------

$ProjectRoot = (Get-Location).Path
$AwsProfile  = "aerora-adp24"
$Region      = "us-east-1"

$ExpectedAccount = "273709947018"
$Bucket          = "aerora-adp24-273709947018-us-east-1"
$WorkerInstance  = "i-049bfc8c905599866"

$RemoteRoot      = "/opt/dlami/nvme/adp24/workspace/adp24-sim"
$IsaacRoot       = "/opt/dlami/nvme/adp24/isaac-sim"
$Adp24Root       = "/opt/dlami/nvme/adp24"
$CacheRoot       = "/opt/dlami/nvme/adp24/isaac-cache"
$RemoteLogRoot   = "/opt/dlami/nvme/adp24/logs"

$RunId = Get-Date -Format "yyyyMMdd_HHmmss"

$ReportRoot = Join-Path $ProjectRoot "reports\bootstrap"
$LocalReport = Join-Path $ReportRoot "bootstrap_$RunId.txt"

$StagePrefix = "s3://$Bucket/automation/bootstrap/$RunId"

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------

function Write-Section {
    param([string]$Text)
    Write-Host ""
    Write-Host ("=" * 78) -ForegroundColor DarkCyan
    Write-Host $Text -ForegroundColor Cyan
    Write-Host ("=" * 78) -ForegroundColor DarkCyan
}

function Write-OK {
    param([string]$Text)
    Write-Host "[OK] $Text" -ForegroundColor Green
}

function Write-Warn {
    param([string]$Text)
    Write-Host "[WARN] $Text" -ForegroundColor Yellow
}

function Write-Fail {
    param([string]$Text)
    Write-Host "[FAIL] $Text" -ForegroundColor Red
}

function Invoke-Aws {
    param(
        [Parameter(Mandatory=$true)]
        [string[]]$Arguments
    )

    $result = & aws @Arguments 2>&1

    if ($LASTEXITCODE -ne 0) {
        throw "AWS CLI failed:`naws $($Arguments -join ' ')`n$result"
    }

    return $result
}

function Write-AsciiFile {
    param(
        [Parameter(Mandatory=$true)][string]$Path,
        [Parameter(Mandatory=$true)][string]$Content
    )

    [System.IO.File]::WriteAllText(
        $Path,
        $Content,
        [System.Text.Encoding]::ASCII
    )
}

function Get-RemoteCommandStatus {
    param([string]$CommandId)

    $s = & aws ssm get-command-invocation `
        --profile $AwsProfile `
        --region $Region `
        --command-id $CommandId `
        --instance-id $WorkerInstance `
        --query "Status" `
        --output text 2>&1

    if ($LASTEXITCODE -ne 0) {
        throw "Unable to read SSM command status: $s"
    }

    return ([string]$s).Trim()
}

# ---------------------------------------------------------------------------
# START
# ---------------------------------------------------------------------------

Write-Section "AERORA AD-P24 REAL-WORLD BOOTSTRAP"

Write-Host "Project root : $ProjectRoot"
Write-Host "AWS profile  : $AwsProfile"
Write-Host "AWS region   : $Region"
Write-Host "AWS account  : $ExpectedAccount"
Write-Host "S3 bucket    : $Bucket"
Write-Host "GPU worker   : $WorkerInstance"
Write-Host "Run ID       : $RunId"

# ---------------------------------------------------------------------------
# 1. LOCAL PROJECT VALIDATION
# ---------------------------------------------------------------------------

Write-Section "1/10 ??? LOCAL PROJECT VALIDATION"

$requiredFiles = @(
    "configs\project.yaml",
    "simulation\common\config\adp24_digital_twin.yaml",
    "simulation\common\scenarios\industrial_wall_smoke.yaml",
    "simulation\common\schemas\dataset_manifest.schema.json",
    "simulation\isaac\scripts\adp24_scene.py"
)

foreach ($relativePath in $requiredFiles) {
    $fullPath = Join-Path $ProjectRoot $relativePath

    if (-not (Test-Path -LiteralPath $fullPath -PathType Leaf)) {
        throw "Required project file is missing: $relativePath"
    }

    Write-OK $relativePath
}

if (-not (Test-Path (Join-Path $ProjectRoot ".git"))) {
    Write-Warn "Git repository was not detected at project root."
}

# ---------------------------------------------------------------------------
# 2. AWS IDENTITY
# ---------------------------------------------------------------------------

Write-Section "2/10 ??? AWS IDENTITY AND REGION"

$identityJson = Invoke-Aws @(
    "sts","get-caller-identity",
    "--profile",$AwsProfile,
    "--region",$Region,
    "--output","json"
)

$identity = ($identityJson -join "`n") | ConvertFrom-Json

if ($identity.Account -ne $ExpectedAccount) {
    throw "Wrong AWS account. Expected $ExpectedAccount, got $($identity.Account)."
}

Write-OK "AWS account verified: $($identity.Account)"
Write-OK "AWS ARN: $($identity.Arn)"

# ---------------------------------------------------------------------------
# 3. S3 VALIDATION
# ---------------------------------------------------------------------------

Write-Section "3/10 ??? S3 DATA PLANE"

$headBucket = & aws s3api head-bucket `
    --profile $AwsProfile `
    --region $Region `
    --bucket $Bucket 2>&1

if ($LASTEXITCODE -ne 0) {
    throw "Cannot access S3 bucket $($Bucket).`n$headBucket"
}

Write-OK "S3 bucket accessible: s3://$Bucket"

$prefixes = @(
    "raw/",
    "synthetic/",
    "real/",
    "processed/",
    "manifests/",
    "validation/",
    "models/",
    "checkpoints/",
    "candidates/",
    "production/",
    "experiments/",
    "simulation/",
    "reports/",
    "logs/",
    "automation/"
)

foreach ($prefix in $prefixes) {
    $marker = Join-Path $env:TEMP ("adp24_" + ($prefix -replace "[/\\]","_") + ".txt")
    Set-Content -Path $marker -Value "AD-P24 prefix: $prefix" -Encoding ASCII

    Invoke-Aws @(
        "s3","cp",
        $marker,
        "s3://$Bucket/$prefix.bootstrap/$RunId.txt",
        "--profile",$AwsProfile,
        "--region",$Region
    ) | Out-Null

    Remove-Item $marker -Force -ErrorAction SilentlyContinue
}

Write-OK "Required S3 project prefixes verified/staged."

# ---------------------------------------------------------------------------
# 4. ECR VALIDATION
# ---------------------------------------------------------------------------

Write-Section "4/10 ??? ECR"

$ecrRepos = @(
    "adp24-sim",
    "adp24-data",
    "adp24-train",
    "adp24-eval",
    "adp24-edge"
)

$ecrArgs = @(
    "ecr","describe-repositories"
)

foreach ($repo in $ecrRepos) {
    $ecrArgs += @("--repository-names",$repo)
}

$ecrArgs += @(
    "--profile",$AwsProfile,
    "--region",$Region,
    "--output","json"
)

$ecrJson = Invoke-Aws $ecrArgs

$ecr = ($ecrJson -join "`n") | ConvertFrom-Json

foreach ($repo in $ecrRepos) {
    $found = $ecr.repositories | Where-Object { $_.repositoryName -eq $repo }

    if (-not $found) {
        Write-Warn "ECR repository missing: $repo"
    }
    else {
        Write-OK "ECR repository: $repo"
    }
}

# ---------------------------------------------------------------------------
# 5. CLOUDWATCH VALIDATION
# ---------------------------------------------------------------------------

Write-Section "5/10 ??? CLOUDWATCH"

$logGroup = "/aerora/adp24"

$logCheck = & aws logs describe-log-groups `
    --profile $AwsProfile `
    --region $Region `
    --log-group-name-prefix $logGroup `
    --query "logGroups[?logGroupName=='$logGroup'].logGroupName" `
    --output text 2>&1

if ($LASTEXITCODE -ne 0) {
    Write-Warn "CloudWatch verification returned: $logCheck"
}
else {
    Write-OK "CloudWatch log group check complete."
}

# ---------------------------------------------------------------------------
# 6. EC2 WORKER VALIDATION
# ---------------------------------------------------------------------------

Write-Section "6/10 ??? GPU WORKER"

$instanceJson = Invoke-Aws @(
    "ec2","describe-instances",
    "--profile",$AwsProfile,
    "--region",$Region,
    "--instance-ids",$WorkerInstance,
    "--output","json"
)

$instanceData = ($instanceJson -join "`n") | ConvertFrom-Json
$instance = $instanceData.Reservations[0].Instances[0]

if ($instance.State.Name -ne "running") {
    throw "Dedicated AD-P24 worker is not running. Current state: $($instance.State.Name)"
}

Write-OK "Worker state: $($instance.State.Name)"
Write-OK "Worker type: $($instance.InstanceType)"
Write-OK "Worker private IP: $($instance.PrivateIpAddress)"

# SSM must be online.
$ssmJson = Invoke-Aws @(
    "ssm","describe-instance-information",
    "--profile",$AwsProfile,
    "--region",$Region,
    "--filters","Key=InstanceIds,Values=$WorkerInstance",
    "--output","json"
)

$ssmInfo = ($ssmJson -join "`n") | ConvertFrom-Json

if (-not $ssmInfo.InstanceInformationList -or $ssmInfo.InstanceInformationList.Count -eq 0) {
    throw "Worker is not visible through Systems Manager."
}

Write-OK "SSM worker registration detected."

# ---------------------------------------------------------------------------
# 7. BUILD REMOTE BOOTSTRAP
# ---------------------------------------------------------------------------

Write-Section "7/10 ??? BUILD REMOTE ENGINEERING BOOTSTRAP"

$stageDir = Join-Path $env:TEMP "adp24-realworld-$RunId"
New-Item -ItemType Directory -Path $stageDir -Force | Out-Null

$remoteScriptPath = Join-Path $stageDir "adp24_remote_bootstrap.sh"

$remoteScript = @'
#!/usr/bin/env bash
set -Eeuo pipefail

RUN_ID="__RUN_ID__"

ADP24="/opt/dlami/nvme/adp24"
PROJECT="/opt/dlami/nvme/adp24/workspace/adp24-sim"
ISAAC="/opt/dlami/nvme/adp24/isaac-sim"
CACHE="/opt/dlami/nvme/adp24/isaac-cache"
LOGDIR="/opt/dlami/nvme/adp24/logs"
RENDERDIR="/opt/dlami/nvme/adp24/renders"

S3="s3://aerora-adp24-273709947018-us-east-1"

mkdir -p \
  "$ADP24" \
  "$PROJECT" \
  "$PROJECT/configs" \
  "$PROJECT/simulation/common/config" \
  "$PROJECT/simulation/common/scenarios" \
  "$PROJECT/simulation/common/schemas" \
  "$PROJECT/simulation/isaac/scripts" \
  "$PROJECT/simulation/results" \
  "$PROJECT/data/synthetic" \
  "$PROJECT/reports" \
  "$LOGDIR" \
  "$RENDERDIR" \
  "$CACHE"

echo "============================================================"
echo "AD-P24 REMOTE REAL-WORLD BOOTSTRAP"
echo "RUN_ID=$RUN_ID"
echo "TIME=$(date -Is)"
echo "============================================================"

echo
echo "=== OPERATING SYSTEM ==="
cat /etc/os-release | head -n 8 || true
uname -a || true

echo
echo "=== GPU ==="
nvidia-smi --query-gpu=name,driver_version,memory.total,memory.used,temperature.gpu --format=csv,noheader

echo
echo "=== CUDA ==="
nvidia-smi | grep -E "CUDA Version|Driver Version" || true

echo
echo "=== ISAAC SIM ==="
test -x "$ISAAC/isaac-sim.sh"
test -x "$ISAAC/python.sh"
"$ISAAC/python.sh" --version

echo
echo "=== ISAAC PYTHON API ==="
"$ISAAC/python.sh" - <<'PY'
import sys
print("PYTHON_OK", sys.version)

import omni
print("OMNI_OK")

import isaacsim
print("ISAACSIM_OK")

import omni.kit.app
print("OMNI_KIT_OK")
PY

echo
echo "=== ROS 2 / GAZEBO ==="
set +u
source /opt/ros/humble/setup.bash
set -u
ros2 --help >/dev/null
ros2 pkg list >/dev/null
ign gazebo --version

echo
echo "=== ROS-GAZEBO PACKAGES ==="
ros2 pkg list | grep -E "ros_gz|ros_gz_sim|ros_gz_bridge" | head -n 30 || true

echo
echo "=== PROJECT FILES ==="
find "$PROJECT" -maxdepth 5 -type f | sort | head -n 100

# -------------------------------------------------------------------------
# Isaac Sim 6.1 API compatibility corrections
# -------------------------------------------------------------------------

echo
echo "=== ISAAC 6.1 API NORMALIZATION ==="

python3 - <<'PY'
from pathlib import Path

p = Path("/opt/dlami/nvme/adp24/workspace/adp24-sim/simulation/isaac/scripts/adp24_scene.py")

if not p.exists():
    raise SystemExit(f"Missing scene script: {p}")

original = p.read_text()

backup = p.with_suffix(p.suffix + ".pre_realworld_bootstrap")
if not backup.exists():
    backup.write_text(original)

s = original
s = s.replace("cube.CreateSize(1.0)", "cube.CreateSizeAttr(1.0)")
s = s.replace("cyl.CreateRadius(radius)", "cyl.CreateRadiusAttr(radius)")
s = s.replace("cyl.CreateHeight(height)", "cyl.CreateHeightAttr(height)")

p.write_text(s)

print("SCENE_SCRIPT_NORMALIZED")
print("PATH=", p)
PY

# -------------------------------------------------------------------------
# Isaac cache on large NVMe.
# Do not modify or format the LVM volume.
# -------------------------------------------------------------------------

echo
echo "=== ISAAC CACHE ==="

mkdir -p "$CACHE/kit-cache"

if [ -e "$ISAAC/kit/cache" ] && [ ! -L "$ISAAC/kit/cache" ]; then
    mv "$ISAAC/kit/cache" "$ISAAC/kit/cache.pre_realworld_bootstrap"
fi

ln -sfn "$CACHE/kit-cache" "$ISAAC/kit/cache"

chown -h ubuntu:ubuntu "$ISAAC/kit/cache" || true

echo "ISAAC_CACHE=$CACHE/kit-cache"

# -------------------------------------------------------------------------
# Compile scene using Isaac Python.
# -------------------------------------------------------------------------

echo
echo "=== SCENE COMPILE CHECK ==="

"$ISAAC/python.sh" -m py_compile \
  "$PROJECT/simulation/isaac/scripts/adp24_scene.py"

echo "SCENE_COMPILE=PASS"

# -------------------------------------------------------------------------
# Digital twin configuration validation.
# -------------------------------------------------------------------------

echo
echo "=== DIGITAL TWIN CONFIGURATION ==="

python3 - <<'PY'
from pathlib import Path
import yaml

p = Path("/opt/dlami/nvme/adp24/workspace/adp24-sim/simulation/common/config/adp24_digital_twin.yaml")

if not p.exists():
    raise SystemExit("Digital twin configuration missing")

d = yaml.safe_load(p.read_text())

aircraft = d.get("aircraft", {})
print("AIRCRAFT_ID=", aircraft.get("id"))
print("MTOW_KG=", aircraft.get("mtow_kg"))
print("ROTOR_COUNT=", aircraft.get("rotor_count"))
print("STATIC_THRUST_TARGET_KGF_TOTAL=", aircraft.get("static_thrust_target_kgf_total"))
print("STATIC_THRUST_TARGET_KGF_PER_ROTOR=", aircraft.get("static_thrust_target_kgf_per_rotor"))
PY

# -------------------------------------------------------------------------
# Run the actual AD-P24 Isaac scene.
# -------------------------------------------------------------------------

echo
echo "============================================================"
echo "=== AD-P24 ISAAC SIM REAL SCENE ==="
echo "============================================================"

SCENE_LOG="$LOGDIR/adp24_realworld_scene_${RUN_ID}.log"

set +e

timeout 300 "$ISAAC/python.sh" \
  "$PROJECT/simulation/isaac/scripts/adp24_scene.py" \
  >"$SCENE_LOG" 2>&1

SCENE_RC=$?

set -e

echo "SCENE_RC=$SCENE_RC"

echo
echo "=== SCENE LOG TAIL ==="
tail -n 120 "$SCENE_LOG" || true

USD="$CACHE/adp24_phase1.usda"

if [ -f "$USD" ]; then
    USD_SIZE=$(stat -c%s "$USD")
    echo "USD_PATH=$USD"
    echo "USD_SIZE=$USD_SIZE"
else
    USD_SIZE=0
    echo "USD_PATH_MISSING"
fi

# -------------------------------------------------------------------------
# Basic USD integrity check.
# -------------------------------------------------------------------------

if [ "$SCENE_RC" -ne 0 ]; then
    echo "SCENE_STATUS=FAILED"
else
    if [ "$USD_SIZE" -le 100 ]; then
        echo "SCENE_STATUS=FAILED_EMPTY_OR_INVALID_USD"
        SCENE_RC=20
    else
        echo "SCENE_STATUS=PASS"
    fi
fi

# -------------------------------------------------------------------------
# Create a reproducibility manifest.
# -------------------------------------------------------------------------

MANIFEST="$PROJECT/simulation/results/run_manifest_${RUN_ID}.json"

cat > "$MANIFEST" <<EOF
{
  "project": "aerora-adp24-ai",
  "aircraft": "AD-P24",
  "run_id": "$RUN_ID",
  "simulator": "isaac_sim",
  "isaac_sim": "6.1.0",
  "ros2": "humble",
  "gazebo": "6.x",
  "scene_exit_code": $SCENE_RC,
  "usd_size_bytes": $USD_SIZE,
  "baseline": {
    "mtow_kg": 24.0,
    "rotor_count": 6,
    "static_thrust_target_kgf_total": 60.0,
    "static_thrust_target_kgf_per_rotor": 10.0,
    "battery_cells_series": 14,
    "battery_capacity_ah": 30.0,
    "battery_nominal_voltage_v": 51.8,
    "paint_tank_l": 6.0
  },
  "safety": {
    "ai_direct_motor_control": false,
    "autonomous_paint_activation": false,
    "physical_flight_release": false,
    "human_approval_required_for_model_release": true,
    "human_approval_required_for_flight_release": true
  },
  "verification": {
    "physical_geometry_verified": false,
    "mass_properties_verified": false,
    "propulsion_verified": false,
    "sensor_calibration_verified": false,
    "flight_dynamics_verified": false
  }
}
EOF

# -------------------------------------------------------------------------
# Upload artifacts to S3.
# -------------------------------------------------------------------------

echo
echo "=== S3 ARTIFACT UPLOAD ==="

aws s3 cp \
  "$SCENE_LOG" \
  "$S3/reports/bootstrap/$RUN_ID/adp24_realworld_scene.log"

aws s3 cp \
  "$MANIFEST" \
  "$S3/manifests/simulation/$RUN_ID/run_manifest.json"

if [ -f "$USD" ]; then
    aws s3 cp \
      "$USD" \
      "$S3/simulation/runs/$RUN_ID/adp24_phase1.usda"
fi

echo "S3_RUN_PREFIX=$S3/simulation/runs/$RUN_ID/"

# -------------------------------------------------------------------------
# TensorFlow GPU smoke.
# -------------------------------------------------------------------------

echo
echo "=== TENSORFLOW GPU SMOKE ==="

TF_STATUS="NOT_RUN"

if "$ISAAC/python.sh" - <<'PY'
try:
    import tensorflow as tf
    print("TENSORFLOW_VERSION=", tf.__version__)
    print("TF_GPU_DEVICES=", tf.config.list_physical_devices("GPU"))
except Exception as e:
    print("TENSORFLOW_IMPORT_ERROR=", repr(e))
    raise
PY
then
    TF_STATUS="PASS"
else
    TF_STATUS="NOT_READY"
fi

echo "TENSORFLOW_GPU_STATUS=$TF_STATUS"

# -------------------------------------------------------------------------
# Final status.
# -------------------------------------------------------------------------

echo
echo "============================================================"

if [ "$SCENE_RC" -eq 0 ] && [ "$USD_SIZE" -gt 100 ]; then
    echo "ADP24_BOOTSTRAP_STATUS=PASS"
else
    echo "ADP24_BOOTSTRAP_STATUS=FAILED"
fi

echo "RUN_ID=$RUN_ID"
echo "REPORT=$SCENE_LOG"
echo "MANIFEST=$MANIFEST"
echo "============================================================"

exit "$SCENE_RC"
'@

$remoteScript = $remoteScript.Replace("__RUN_ID__", $RunId)

Write-AsciiFile $remoteScriptPath $remoteScript

Write-OK "Remote bootstrap generated."

# ---------------------------------------------------------------------------
# 8. UPLOAD SOURCE + REMOTE BOOTSTRAP
# ---------------------------------------------------------------------------

Write-Section "8/10 ??? STAGE SOURCE AND REMOTE BOOTSTRAP"

Invoke-Aws @(
    "s3","cp",
    $remoteScriptPath,
    "$StagePrefix/adp24_remote_bootstrap.sh",
    "--profile",$AwsProfile,
    "--region",$Region
) | Out-Null

$sourceMap = @(
    @{ Local="configs\project.yaml"; Remote="configs/project.yaml" },
    @{ Local="simulation\common\config\adp24_digital_twin.yaml"; Remote="simulation/common/config/adp24_digital_twin.yaml" },
    @{ Local="simulation\common\scenarios\industrial_wall_smoke.yaml"; Remote="simulation/common/scenarios/industrial_wall_smoke.yaml" },
    @{ Local="simulation\common\schemas\dataset_manifest.schema.json"; Remote="simulation/common/schemas/dataset_manifest.schema.json" },
    @{ Local="simulation\isaac\scripts\adp24_scene.py"; Remote="simulation/isaac/scripts/adp24_scene.py" }
)

foreach ($item in $sourceMap) {
    $local = Join-Path $ProjectRoot $item.Local

    Invoke-Aws @(
        "s3","cp",
        $local,
        "$StagePrefix/source/$($item.Remote)",
        "--profile",$AwsProfile,
        "--region",$Region
    ) | Out-Null

    Write-OK $item.Local
}

Write-OK "Staging prefix: $StagePrefix"

# ---------------------------------------------------------------------------
# 9. SEND ONE SSM TRANSACTION
# ---------------------------------------------------------------------------

Write-Section "9/10 ??? LAUNCH ONE REMOTE ENGINEERING TRANSACTION"

$commands = @(
    "set -e",
    "mkdir -p '$RemoteRoot/configs'",
    "mkdir -p '$RemoteRoot/simulation/common/config'",
    "mkdir -p '$RemoteRoot/simulation/common/scenarios'",
    "mkdir -p '$RemoteRoot/simulation/common/schemas'",
    "mkdir -p '$RemoteRoot/simulation/isaac/scripts'",
    "aws s3 cp '$StagePrefix/source/configs/project.yaml' '$RemoteRoot/configs/project.yaml'",
    "aws s3 cp '$StagePrefix/source/simulation/common/config/adp24_digital_twin.yaml' '$RemoteRoot/simulation/common/config/adp24_digital_twin.yaml'",
    "aws s3 cp '$StagePrefix/source/simulation/common/scenarios/industrial_wall_smoke.yaml' '$RemoteRoot/simulation/common/scenarios/industrial_wall_smoke.yaml'",
    "aws s3 cp '$StagePrefix/source/simulation/common/schemas/dataset_manifest.schema.json' '$RemoteRoot/simulation/common/schemas/dataset_manifest.schema.json'",
    "aws s3 cp '$StagePrefix/source/simulation/isaac/scripts/adp24_scene.py' '$RemoteRoot/simulation/isaac/scripts/adp24_scene.py'",
    "aws s3 cp '$StagePrefix/adp24_remote_bootstrap.sh' /tmp/adp24_remote_bootstrap.sh",
    "chmod +x /tmp/adp24_remote_bootstrap.sh",
    "RUN_ID='$RunId' /tmp/adp24_remote_bootstrap.sh"
)

$ssmParameterFile = Join-Path $stageDir "ssm_parameters.json"

$ssmParameters = @{
    commands = $commands
} | ConvertTo-Json -Depth 5

Write-AsciiFile $ssmParameterFile $ssmParameters

$commandIdOutput = & aws ssm send-command `
    --profile $AwsProfile `
    --region $Region `
    --instance-ids $WorkerInstance `
    --document-name "AWS-RunShellScript" `
    --comment "AD-P24 real-world bootstrap $RunId" `
    --parameters "file://$ssmParameterFile" `
    --query "Command.CommandId" `
    --output text 2>&1

if ($LASTEXITCODE -ne 0) {
    throw "Failed to send SSM command: $commandIdOutput"
}

$CommandId = ([string]$commandIdOutput).Trim()

if ([string]::IsNullOrWhiteSpace($CommandId)) {
    throw "SSM did not return a command ID."
}

Write-OK "SSM command: $CommandId"

# ---------------------------------------------------------------------------
# WAIT
# ---------------------------------------------------------------------------

Write-Host ""
Write-Host "Waiting for remote bootstrap. Isaac Sim can take time to initialize..." -ForegroundColor Yellow

$terminalStates = @(
    "Success",
    "Failed",
    "Cancelled",
    "TimedOut",
    "Undeliverable",
    "Terminated"
)

$Status = "Pending"

for ($attempt = 1; $attempt -le 60; $attempt++) {

    Start-Sleep -Seconds 10

    $Status = Get-RemoteCommandStatus -CommandId $CommandId

    Write-Host ("  {0,3}/60  {1}" -f $attempt,$Status)

    if ($terminalStates -contains $Status) {
        break
    }
}

# ---------------------------------------------------------------------------
# 10. COLLECT RESULTS
# ---------------------------------------------------------------------------

Write-Section "10/10 ??? COLLECT RESULTS"

$stdout = & aws ssm get-command-invocation `
    --profile $AwsProfile `
    --region $Region `
    --command-id $CommandId `
    --instance-id $WorkerInstance `
    --query "StandardOutputContent" `
    --output text 2>&1

$stdoutExit = $LASTEXITCODE

$stderr = & aws ssm get-command-invocation `
    --profile $AwsProfile `
    --region $Region `
    --command-id $CommandId `
    --instance-id $WorkerInstance `
    --query "StandardErrorContent" `
    --output text 2>&1

$stderrExit = $LASTEXITCODE

New-Item -ItemType Directory -Path $ReportRoot -Force | Out-Null

$reportContent = @"
===============================================================================
AERORA AD-P24 REAL-WORLD BOOTSTRAP REPORT
===============================================================================

RUN_ID:
$RunId

AWS ACCOUNT:
$ExpectedAccount

AWS REGION:
$Region

WORKER:
$WorkerInstance

SSM COMMAND:
$CommandId

FINAL STATUS:
$Status

S3 STAGING:
$StagePrefix

===============================================================================
STANDARD OUTPUT
===============================================================================

$($stdout -join "`n")

===============================================================================
STANDARD ERROR
===============================================================================

$($stderr -join "`n")

===============================================================================
ENGINEERING RELEASE STATE
===============================================================================

This bootstrap validates the development/simulation infrastructure only.

It does NOT establish:
- physical geometry verification
- mass/CG/inertia verification
- propulsion bench validation
- battery validation
- sensor calibration validation
- flight-dynamics validation
- AI performance acceptance
- autonomous flight release
- autonomous paint activation
- DGCA/regulatory approval

===============================================================================
"@

Set-Content -Path $LocalReport -Value $reportContent -Encoding UTF8

Write-Host ""
Write-Host "Report saved:" -ForegroundColor Green
Write-Host $LocalReport

# ---------------------------------------------------------------------------
# GIT RECORD
# ---------------------------------------------------------------------------

if (Test-Path (Join-Path $ProjectRoot ".git")) {
    try {
        git add reports/bootstrap 2>$null
        git commit -m "Add AD-P24 real-world bootstrap report $RunId" 2>$null
    }
    catch {
        Write-Warn "Git report commit could not be completed automatically."
    }
}

# ---------------------------------------------------------------------------
# CLEAN TEMP FILES
# ---------------------------------------------------------------------------

Remove-Item $stageDir -Recurse -Force -ErrorAction SilentlyContinue

# ---------------------------------------------------------------------------
# FINAL USER OUTPUT
# ---------------------------------------------------------------------------

if ($Status -eq "Success") {

    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Green
    Write-Host " AD-P24 REAL-WORLD DEVELOPMENT BOOTSTRAP: PASS" -ForegroundColor Green
    Write-Host "============================================================" -ForegroundColor Green

    Write-Host ""
    Write-Host "The environment has passed the remote bootstrap transaction."
    Write-Host ""
    Write-Host "Run ID:        $RunId"
    Write-Host "SSM Command:   $CommandId"
    Write-Host "S3 run prefix: $Bucket/simulation/runs/$RunId/"
    Write-Host "Report:        $LocalReport"
    Write-Host ""
    Write-Host "Next engineering work is the actual AD-P24 digital-twin layer:"
    Write-Host "  1. rigid-body dynamics"
    Write-Host "  2. six independent propulsion channels"
    Write-Host "  3. measured/CAD mass properties"
    Write-Host "  4. sensor models and frames"
    Write-Host "  5. ROS 2 interfaces"
    Write-Host "  6. synthetic-data factory"
    Write-Host "  7. TensorFlow training"
    Write-Host "  8. evaluation/failure mining"
    Write-Host "  9. SIL/HIL"
    Write-Host " 10. controlled physical validation"
    Write-Host ""
}
else {

    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Red
    Write-Host " AD-P24 REAL-WORLD BOOTSTRAP: FAILED" -ForegroundColor Red
    Write-Host "============================================================" -ForegroundColor Red

    Write-Host ""
    Write-Host "SSM status: $Status"
    Write-Host "Command:    $CommandId"
    Write-Host "Report:     $LocalReport"
    Write-Host ""
    Write-Host "Open the report for the exact Isaac Sim / ROS / GPU error."
    Write-Host ""

    exit 1
}





