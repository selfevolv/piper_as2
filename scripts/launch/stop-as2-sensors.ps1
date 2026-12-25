param([ValidateRange(1,65535)][int]$Port)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (!$Port) {
    $Port = & "$root\.venvs\dds310\Scripts\python.exe" -B -c "import sys; sys.path.insert(0,sys.argv[1]); from runtime.config.runtime_config import SENSOR_PORT; print(SENSOR_PORT)" "$root\workstation"
    if ($LASTEXITCODE) { throw 'Unable to read sensor port.' }
}
$flag=Join-Path $root ".cache\sensors\stop-$Port"
[IO.File]::WriteAllText($flag,'stop')
Write-Host "Stop requested for the AS2 sensor web server on port $Port."
