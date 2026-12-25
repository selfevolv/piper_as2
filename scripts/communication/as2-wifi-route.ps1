# Windows: route only the confirmed AS2 participant locator through its own STA IP.
[CmdletBinding()]
param([Parameter(Mandatory)][ipaddress]$Source,
      [Parameter(Mandatory)][ipaddress]$Robot,
      [switch]$Remove)
$ErrorActionPreference='Stop'
$ip=Get-NetIPAddress -AddressFamily IPv4 -IPAddress $Source.IPAddressToString -AddressState Preferred
$nic=Get-NetAdapter -Physical | Where-Object { $_.ifIndex -eq $ip.InterfaceIndex -and $_.InterfaceType -eq 71 -and $_.Status -eq 'Up' }
if (!$nic) {throw 'Expected a physical Wi-Fi address.'}
$target='192.168.123.161/32'
$hop=$Robot.IPAddressToString
$idx=[int]$nic.ifIndex
if ($hop -notmatch '^192\.168\.' -or $ip.PrefixLength -ne 24 -or ($hop -replace '\.\d+$','') -ne ($ip.IPAddress -replace '\.\d+$','')) {
    throw 'The AS2 STA and the Wi-Fi interface must be on the same 192.168.x.0/24.'
}
$present=Get-NetRoute -DestinationPrefix $target -PolicyStore ActiveStore -ErrorAction SilentlyContinue
if ($present -and ($present.NextHop -ne $hop -or $present.InterfaceIndex -ne $idx -or $present.RouteMetric -ne 17)) {throw 'A different host route already exists.'}
if (([bool]$present) -ne ([bool]$Remove)) {Write-Host 'Route is already in the requested state.'; return}
$op=if ($Remove) {'Remove-NetRoute -Confirm:$false'} else {'New-NetRoute -RouteMetric 17'}
$cmd="$op -DestinationPrefix $target -InterfaceIndex $idx -NextHop $hop -PolicyStore ActiveStore -ErrorAction Stop"
$proc=Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Verb RunAs -WindowStyle Hidden -ArgumentList "-NoProfile -NonInteractive -Command $cmd" -Wait -PassThru
if ($proc.ExitCode) {throw "Windows routing failed ($($proc.ExitCode))"}
Get-NetRoute -DestinationPrefix $target -PolicyStore ActiveStore -ErrorAction SilentlyContinue | Format-Table InterfaceAlias,DestinationPrefix,NextHop,RouteMetric
