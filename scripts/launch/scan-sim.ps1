param([switch]$Stop, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$url = 'http://127.0.0.1:8876'
$cache = Join-Path $root '.cache'
$record = Join-Path $cache 'scan-dashboard.pid'
$owner = $null
if (Test-Path -LiteralPath $record) {
    $processId = [int](Get-Content -LiteralPath $record -Raw)
    $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$processId" |
        Where-Object { $_.CommandLine -like '*workstation/app/dashboard/dashboard.py --port 8876*' -and
                       $_.ExecutablePath -eq "$root\.venvs\webrtc\Scripts\python.exe" }
}
if ($Stop) {
    if (!$owner) { return }
    $s = Invoke-RestMethod "$url/api/state" -TimeoutSec 4
    if ($s.active) {
        $body = @{op='shutdown';run=$s.run;revision=$s.revision;sent_ms=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()}
        Invoke-RestMethod "$url/api/control" -Headers @{Origin=$url} -Method Post -Body ($body | ConvertTo-Json) -ContentType 'application/json' | Out-Null
        for ($i=0; $i -lt 80; $i++) {
            $s = Invoke-RestMethod "$url/api/state"
            if (!$s.active) { break }
            Start-Sleep -Milliseconds 250
        }
        if ($s.active) { throw 'Simulation is still active' }
    }
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$processId" |
        Where-Object { $_.CommandLine -like '*workstation/app/dashboard/dashboard.py --port 8876*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId }
    Stop-Process -Id $processId -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $record
    return
}
if (!$owner) {
    if (Get-NetTCPConnection -State Listen -LocalPort 8876 -ErrorAction SilentlyContinue) {
        throw 'Port 8876 is already in use'
    }
    New-Item -Path $cache -ItemType Directory -Force | Out-Null
    $server = Start-Process -FilePath "$root\.venvs\webrtc\Scripts\python.exe" -ArgumentList '-B -u -X utf8 workstation/app/dashboard/dashboard.py --port 8876' -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput "$cache\scan-dashboard.log" -RedirectStandardError "$cache\scan-errors.log"
    Set-Content -LiteralPath $record -Value $server.Id
}
for ($i=0; $i -lt 40; $i++) {
    try { $s = Invoke-RestMethod "$url/api/state" -TimeoutSec 1; break }
    catch { Start-Sleep -Milliseconds 250 }
}
if (!$s.phase) { throw 'Dashboard unavailable. See .cache/scan-errors.log' }
if (!$s.active) {
    $body = @{op='launch';run=$s.run;revision=$s.revision;sent_ms=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()}
    Invoke-RestMethod "$url/api/control" -Headers @{Origin=$url} -Method Post -Body ($body | ConvertTo-Json) -ContentType 'application/json' | Out-Null
}
if (!$NoBrowser) { Start-Process "$url/simulation#nav" }
