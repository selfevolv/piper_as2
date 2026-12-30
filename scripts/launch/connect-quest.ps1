param(
    [switch]$Wireless,
    [switch]$WatchUsb,
    [switch]$NoOpen,
    [ValidateNotNullOrEmpty()][string]$RequestWirelessOn,
    [ValidatePattern('^[A-Za-z0-9_-]+$')][string]$QuestSerial
)
$ErrorActionPreference = 'Stop'
if ($RequestWirelessOn) { $Wireless = $true }
if ($WatchUsb -and $Wireless) { throw 'Use -WatchUsb only for wired sessions.' }
$android = Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) '.cache\android'
$adb = Join-Path $android 'platform-tools\adb.exe'
$metaAdb = Join-Path $env:ProgramFiles 'Meta VR Developer Hub\resources\bin\adb.exe'
if (Test-Path -LiteralPath $metaAdb) { $adb = $metaAdb }
if (!(Test-Path -LiteralPath $adb)) { $adb = (Get-Command adb.exe -ErrorAction Stop).Source }
$folder = New-Item -ItemType Directory -Force -Path (Join-Path $android 'adb-temp')
$previous = $env:TEMP, $env:TMP, $env:TMPDIR
try {
    $env:TEMP = $env:TMP = $env:TMPDIR = $folder.FullName
    $devices = @(& $adb devices -l)
    $devices | Write-Output
    if ($LASTEXITCODE) { throw "Check $folder\adb.log" }
    $pending = @($devices | Where-Object { $_ -match '^\S+\s+unauthorized\b' })
    if ((!$Wireless -or $RequestWirelessOn) -and $pending.Count -eq 1 -and !($devices -match '^\S+\s+device\b')) {
        $target = [regex]::Escape(($pending[0] -split '\s+')[0])
        Write-Host 'Waiting up to 90 seconds. Unlock the headset and accept Allow USB debugging.'
        $deadline = [DateTime]::UtcNow.AddSeconds(90)
        do {
            Start-Sleep -Seconds 2
            $devices = @(& $adb devices -l)
            if ($LASTEXITCODE) { throw "Check $folder\adb.log" }
            $ready = @($devices | Where-Object { $_ -match "^$target\s+device\b" })
        } until ($ready.Count -or [DateTime]::UtcNow -ge $deadline)
        if (!$ready.Count) {
            Write-Warning 'USB debugging approval pending or device disconnected. Reconnect USB with headset awake and retry.'
            return
        }
        $devices = $ready
    }
    $quest = @($devices | Where-Object { $_ -match '^\S+\s+device\s+.*model:Quest' })
    $url = 'http://127.0.0.1:8791/'
    $page = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 4
    if ($page.Content -notmatch 'id="vrPanel"' -or $page.Content -notmatch 'src="/vr.js"' -or $page.Content -match 'src="/vr-(peer|control).js"') { throw 'Start AS2 with -VR first.' }
    if ($Wireless) {
        # Use the headset's current TLS service. The port may change on every reconnect.
        $saved = Join-Path $android 'quest-wireless-serial.txt'
        if (!$QuestSerial -and (Test-Path -LiteralPath $saved)) {
            $QuestSerial = Get-Content -LiteralPath $saved -TotalCount 1
        }
        if (!$QuestSerial -and $quest.Count -eq 1) {
            $connected = ($quest[0] -split '\s+')[0]
            $QuestSerial = & $adb -s $connected shell getprop ro.serialno
        }
        if (!$QuestSerial) { throw 'Specify -QuestSerial or connect one authorized Quest first.' }
        $id = [regex]::Escape($QuestSerial)
        if ($RequestWirelessOn) {
            if (!($quest -match "^$id\s+device\b") -or
                (& $adb -s $QuestSerial shell getprop ro.serialno) -ne $QuestSerial -or
                (& $adb -s $QuestSerial shell getprop ro.product.model) -ne 'Quest 3') {
                throw 'Connect the selected, authorized Quest 3 over USB before requesting wireless debugging.'
            }
            $wifi = @(& $adb -s $QuestSerial shell cmd wifi status)
            if ($wifi -cnotcontains ('Wifi is connected to "' + $RequestWirelessOn + '"')) {
                throw 'Quest is not on the requested Wi-Fi network. Check the SSID.'
            }
            $wifiEnabled = & $adb -s $QuestSerial shell settings get global adb_wifi_enabled
            if ($wifiEnabled -eq '0') {
                Write-Host 'Check the network and approve the temporary wireless debugging prompt in the headset.'
                & $adb -s $QuestSerial shell settings put global adb_wifi_enabled 1
                if ($LASTEXITCODE) { throw 'Wireless debugging request failed.' }
            } elseif ($wifiEnabled -ne '1') { throw 'Cannot read wireless debugging status.' }
        }
        $deadline = [DateTime]::UtcNow.AddSeconds(90)
        do {
            $services = @(& $adb mdns services | Select-String "^adb-$id-\S+\s+_adb-tls-connect\._tcp\.?\s+((?:\d{1,3}\.){3}\d{1,3}:\d{1,5})\s*$")
            if ($services.Count -or !$RequestWirelessOn) { break }
            Start-Sleep -Seconds 2
        } until ([DateTime]::UtcNow -ge $deadline)
        if ($services.Count -ne 1) { throw 'No unique Quest TLS service. Check Wi-Fi and wireless debugging. For a new prompt, connect USB and use -RequestWirelessOn <trusted-SSID>.' }
        $serial = $services[0].Matches[0].Groups[1].Value
        if ($serial.EndsWith(':5555')) { throw 'Refusing the legacy debugging port.' }
        if (!($devices -match ('^' + [regex]::Escape($serial) + '\s+device\b'))) {
            & $adb connect $serial
            if ((& $adb -s $serial get-state) -ne 'device') {
                throw 'Quest offline. Wake the headset and check Wi-Fi and wireless debugging authorization.'
            }
        }
        if ((& $adb -s $serial shell getprop ro.serialno) -ne $QuestSerial -or
            (& $adb -s $serial shell getprop ro.product.model) -ne 'Quest 3' -or
            (& $adb -s $serial shell settings get global adb_wifi_enabled) -ne '1') {
            throw 'Could not verify the authorized wireless Quest 3. Check pairing.'
        }
    } else {
        if ($WatchUsb) {
            $quest = @($quest | Where-Object { $_ -match '^[A-Za-z0-9_-]+\s+device\b' })
        }
        if ($QuestSerial) { $quest = @($quest | Where-Object { ($_ -split '\s+')[0] -eq $QuestSerial }) }
        if ($quest.Count -ne 1) { throw 'Connect one Quest, or select the wireless transport with -Wireless.' }
        $serial = ($quest[0] -split '\s+')[0]
    }
    function Restore-QuestForwarding {
        $binding = @(& $adb -s $serial reverse --list | Where-Object { $_ -match '\s+tcp:8791\s+' })
        if ($LASTEXITCODE) { throw 'Cannot inspect Quest port forwarding.' }
        if ($binding -and !($binding -match '\s+tcp:8791\s+tcp:8791\s*$')) { throw 'Quest port 8791 is already in use.' }
        if (!$binding -or ($Wireless -and ($binding -match '^UsbFfs\s+'))) {
            & $adb -s $serial reverse tcp:8791 tcp:8791
            if ($LASTEXITCODE) { throw 'ADB reverse failed.' }
            $binding = @(& $adb -s $serial reverse --list | Where-Object { $_ -match '\s+tcp:8791\s+tcp:8791\s*$' })
            if ($LASTEXITCODE -or !$binding -or ($Wireless -and ($binding -match '^UsbFfs\s+'))) { throw 'Cannot confirm Quest 8791 forwarding. Keep USB connected.' }
        }
    }
    Restore-QuestForwarding
    if ($Wireless) {
        Set-Content -LiteralPath $saved -Value $QuestSerial -Encoding ascii
        Write-Host 'AS2 8791 forwarded over wireless ADB.'
    }
    if (!$NoOpen) {
        & $adb -s $serial shell am start -a android.intent.action.VIEW -d $url
        if ($LASTEXITCODE) { throw 'Cannot open Quest browser.' }
    }
    if ($WatchUsb) {
        Write-Host 'Watching this USB Quest until Ctrl+C. Reconnect USB after a headset reboot.'
        $waiting = $false
        while ($true) {
            Start-Sleep -Seconds 3
            $devices = @(& $adb devices -l)
            if (!($devices -match ('^' + [regex]::Escape($serial) + '\s+device\s+.*model:Quest'))) {
                if (!$waiting) { Write-Host 'Waiting for the same authorized USB Quest...' }
                $waiting = $true
                continue
            }
            try {
                Restore-QuestForwarding
                if ($waiting) { Write-Host 'Quest port 8791 ready again. Refresh any browser error page.' }
                $waiting = $false
            } catch {
                if (!$waiting) { Write-Warning $_.Exception.Message }
                $waiting = $true
            }
        }
    }
} finally {
    $env:TEMP, $env:TMP, $env:TMPDIR = $previous
}
