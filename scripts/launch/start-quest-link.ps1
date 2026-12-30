param(
    [switch]$Install,
    [switch]$CheckOnly,
    [ValidatePattern('^[A-Za-z0-9]+$')][string]$QuestSerial
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python = Join-Path $root '.venvs\webrtc\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { throw 'Run python scripts/setup/setup_as2.py webrtc first.' }
if ($CheckOnly -and $Install) { throw 'Use -CheckOnly or -Install separately.' }
if ($QuestSerial -and !$Install) { throw '-QuestSerial requires -Install.' }
$options = @()
if ($CheckOnly) { $options = @('--check') }
if ($Install) {
    $adb = Join-Path $env:ProgramFiles 'Meta VR Developer Hub\resources\bin\adb.exe'
    if (!(Test-Path -LiteralPath $adb)) { $adb = Join-Path $root '.cache\android\platform-tools\adb.exe' }
    if (!(Test-Path -LiteralPath $adb)) { $adb = (Get-Command adb.exe -ErrorAction SilentlyContinue).Source }
    if (!$adb) { throw 'Install Android SDK Platform-Tools and add adb.exe to PATH, or use Meta Quest Developer Hub.' }
    $devices = @(& $adb devices -l | Where-Object { $_ -match '^[A-Za-z0-9]+\s+device\s+.*model:Quest_3\b' })
    if ($QuestSerial) { $devices = @($devices | Where-Object { ($_ -split '\s+')[0] -eq $QuestSerial }) }
    if ($devices.Count -ne 1) { throw 'Connect one authorized Quest 3 by USB and keep it awake.' }
    $options = @('--install', $adb, ($devices[0] -split '\s+')[0])
}
& $python -B -u -X utf8 (Join-Path $root 'workstation\communication\quest\wireless.py') @options
if ($LASTEXITCODE) { throw 'Quest pairing stopped. See the address or installation instructions above.' }
