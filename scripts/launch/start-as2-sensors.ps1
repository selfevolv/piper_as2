# Starts the read-only loopback server. Wi-Fi discovery does not modify routes.
[CmdletBinding()]
param(
    [ValidateSet('wifi','wired','rtc','bridge','idle')][string]$Mode='wifi',
    [ipaddress]$Robot='192.168.1.96',
    [ipaddress]$Source,
    [ipaddress]$Wired,
    [string[]]$RelayTopics,
    [int]$Domain=0,
    [ValidateRange(1,65535)][int]$Port,
    [switch]$ArgumentsOnly,
    [switch]$Workspace,
    [switch]$RefreshPeers,
    [switch]$CheckOnly
)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python=Join-Path $root '.venvs\dds310\Scripts\python.exe'
if (!$ArgumentsOnly -and !(Test-Path -LiteralPath $python)) { throw 'Run python scripts/setup/setup_as2.py dds first.' }
if (!$PSBoundParameters.ContainsKey('Robot') -and (Test-Path "$root\.env") -and (Test-Path "$root\.venvs\webrtc\Scripts\python.exe")) {
    $configured = & "$root\.venvs\webrtc\Scripts\python.exe" -B -c "import sys; sys.path.insert(0,sys.argv[1]); from runtime.config.as2_config import local_device; print(local_device()[0])" "$root\workstation"
    if ($configured) { $Robot = [ipaddress]$configured }
}
$trace=Join-Path $root '.cache\sensors\jetson-current.txt'
$ip = $null
$direct = & "$root\scripts\communication\as2-ssh.ps1" -ResolveOnly -Wired $Wired
if (!$direct -and ($RefreshPeers -or $Mode -eq 'wired')) {
    throw 'No matching AS2 Ethernet address. Check the cable and IPv4 settings.'
}
if ($RefreshPeers) {
    if ($CheckOnly) {throw 'RefreshPeers cannot run in CheckOnly mode.'}
    & "$root\scripts\communication\as2-ssh.ps1" -Check -Wired $direct
    $ssh="$env:SystemRoot\System32\OpenSSH\ssh.exe"
    $config=& $ssh -G as2-edu 2>$null
    if (($config -notcontains 'hostname 192.168.123.18') -or ($config -notcontains 'user unitree')) {
        throw 'Configure the as2-edu SSH alias for the trusted wired Jetson first.'
    }
    $scriptText=[IO.File]::ReadAllText("$root\scripts\communication\inspect-as2-ros.sh").Replace([string][char]13,'')
    $encoded=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($scriptText))
    $result=& $ssh -b $direct -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=5 -o ForwardAgent=no as2-edu "printf '%s' '$encoded' | base64 -d | bash"
    if ($LASTEXITCODE -ne 0 -or $result -notcontains 'END_GRAPH' -or
        !($result -match 'udp/192\.168\.123\.161:\d+@.*lidar_driver') -or
        !($result -match 'udp/192\.168\.123\.161:\d+@.*basic_service')) {
        throw 'Incomplete discovery. Keeping the previous trace.'
    }
    $tmp="$trace.new"
    $result | Set-Content -LiteralPath $tmp -Encoding UTF8
    Move-Item -LiteralPath $tmp -Destination $trace -Force
    Write-Host 'Updated the local peer list from the wired Jetson.'
}
$cli=@('--robot',$Robot.IPAddressToString)
if ($direct) {
    $cli+=@('--wired',$direct)
}
$wireless=@(Get-NetAdapter -Physical | Where-Object { $_.InterfaceType -eq 71 -and $_.Status -eq 'Up' })
$wirelessIps=@(foreach ($nic in $wireless) {
    Get-NetIPAddress -InterfaceIndex $nic.ifIndex -AddressFamily IPv4 -AddressState Preferred |
        Where-Object { !$Source -or $_.IPAddress -eq $Source.IPAddressToString }
})
if ($wirelessIps.Count -eq 1) {
    $ip=$wirelessIps[0].IPAddress
    $cli+=@('--wifi',$ip)
    if (!$ArgumentsOnly) { Write-Host "Wi-Fi: $ip / $($wirelessIps[0].InterfaceAlias)" }
} elseif ($Mode -eq 'wifi') {throw 'Specify a single physical Wi-Fi IPv4 with -Source.'}
if ($Mode -eq 'wifi' -or ($Mode -eq 'bridge' -and $ip)) {
    if (!(Test-Path -LiteralPath $trace) -or !(Select-String -Quiet -LiteralPath $trace -Pattern 'udp/192\.168\.123\.161:\d+@')) {
        throw 'No peer discovery trace. Connect the AS2 cable once and run with -RefreshPeers.'
    }
}
if ($Mode -eq 'wired' -and (Get-NetRoute -DestinationPrefix '192.168.123.161/32' -ErrorAction SilentlyContinue)) {
    throw 'Remove the temporary AS2 Wi-Fi route with as2-wifi-route.ps1 -Remove before a wired baseline.'
}
$cli+=@('--domain',$Domain)
if ($ip -or $direct) {
    if ($RelayTopics) { $cli+=@('--relay-topics')+$RelayTopics }
} elseif ($Mode -eq 'bridge') {
    throw 'Local DDS bridge mode requires a Wi-Fi or wired address.'
}
if ($ArgumentsOnly) { return $cli }
if ($Port) { $cli+=@('--port',$Port) }
if ($Workspace) { $cli+='--workspace' }
if ($Mode -ne 'idle') { $cli+=@('--start',$Mode) }
if ($CheckOnly) {Write-Host 'AS2 preflight passed.';return}
& $python -X utf8 -u "$PSScriptRoot\as2-sensors.py" @cli
