# One local console. Acquisition and device connections require explicit user actions.
param([switch]$VR)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python = Join-Path $root '.venvs\webrtc\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { throw 'Run python scripts/setup/setup_as2.py first.' }
& npm.cmd --prefix (Join-Path $root "dependencies/node") run build
if ($LASTEXITCODE) { throw 'Vue build failed. Run python scripts/setup/setup_as2.py ui first.' }

$network = & (Join-Path $PSScriptRoot 'start-as2-sensors.ps1') -Mode idle -ArgumentsOnly
$options = @()
if ($VR) { $options += '--vr' }
& $python -B -u -X utf8 (Join-Path $root 'workstation\app\dashboard\dashboard.py') @options --sensors @network
if ($LASTEXITCODE) { throw "Dashboard exited with code $LASTEXITCODE" }
