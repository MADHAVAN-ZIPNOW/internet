# Checks OfficeLink on the real village laptop and writes PASS/FAIL reports.
# Stages Before, Apps, Whole and After only READ settings. Crash ends the village app.
param(
    [ValidateSet('Before', 'Apps', 'Whole', 'After', 'Crash')][string]$Stage,
    [string]$OfficeIp = '',
    [int]$SocksPort = 1080,
    [string]$Reports = "$([Environment]::GetFolderPath('Desktop'))\OfficeLink-reports"
)
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'Network\netlib.ps1')
New-Item -ItemType Directory -Force $Reports | Out-Null

if (-not $Stage) {
    Write-Host "`n1 Before  - run first, app disconnected (saves your normal settings)"
    Write-Host '2 Apps    - connected in "Selected Applications"'
    Write-Host '3 Whole   - connected in "Full Tunnel"'
    Write-Host '4 After   - disconnected again (also after a restart or power-cut test)'
    Write-Host '5 Crash   - connected in "Full Tunnel": ends the app and checks recovery'
    $choice = Read-Host 'Stage number'
    $Stage = @{ '1' = 'Before'; '2' = 'Apps'; '3' = 'Whole'; '4' = 'After'; '5' = 'Crash' }[$choice]
    if (-not $Stage) { return }
}
if ($Stage -eq 'Crash' -and -not (Test-OfficeLinkAdmin)) {
    Start-Process powershell -Verb RunAs -ArgumentList "-NoExit -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Stage Crash -SocksPort $SocksPort -Reports `"$Reports`""
    return
}

$lines = New-Object Collections.ArrayList
$failed = 0
function Say([string]$Text) { Write-Host $Text; [void]$lines.Add($Text) }
function Check([string]$What, [bool]$Passed, [string]$Detail = '') {
    if (-not $Passed) { $script:failed++ }
    Say ("{0}  {1}  {2}" -f $(if ($Passed) { 'PASS' } else { 'FAIL' }), $What, $Detail)
}

function Get-PublicIp([string[]]$Extra = @()) {
    $out = & "$env:SystemRoot\System32\curl.exe" -s --max-time 25 @Extra https://api.ipify.org
    if ($LASTEXITCODE -eq 0 -and "$out" -match '^[0-9a-fA-F\.:]+$') { "$out" } else { '' }
}

# What a real browser sees: headless Edge with a throwaway profile.
function Get-BrowserIp([string]$Proxy) {
    $edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $edge) { return '' }
    $profileDir = Join-Path $env:TEMP "olt-check-$([guid]::NewGuid().ToString('N'))"
    $out = "$profileDir.txt"
    $arguments = @('--headless=new', '--disable-gpu', '--no-first-run', "--user-data-dir=`"$profileDir`"", '--dump-dom')
    if ($Proxy) { $arguments += "--proxy-server=$Proxy" } else { $arguments += '--no-proxy-server' }
    $process = Start-Process $edge -ArgumentList ($arguments + 'https://api.ipify.org') -RedirectStandardOutput $out -WindowStyle Hidden -PassThru
    if (-not $process.WaitForExit(45000)) { $process.Kill() }
    Start-Sleep -Seconds 1
    $text = "$(Get-Content $out -Raw -ErrorAction SilentlyContinue)"
    Remove-Item $profileDir, $out -Recurse -Force -ErrorAction SilentlyContinue
    if ($text -match '>\s*(\d{1,3}(\.\d{1,3}){3})\s*<') { $Matches[1] } else { '' }
}

# Only settings that should not change by themselves (not DHCP addresses or hotspot routes).
function Get-Settings {
    $adapters = @(Get-NetAdapter | Where-Object { $_.Name -ne 'OfficeLink' } | Sort-Object Name)
    return [ordered]@{
        'manual DNS servers'   = @($adapters | ForEach-Object { "$($_.Name): $((Get-StaticDns "$($_.InterfaceGuid)" 'Tcpip') -join ',') / $((Get-StaticDns "$($_.InterfaceGuid)" 'Tcpip6') -join ',')" })
        'interface metrics'    = @($adapters | ForEach-Object {
                $i = Get-NetIPInterface -InterfaceIndex $_.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue
                if ($i) { "$($_.Name): automatic=$($i.AutomaticMetric)$(if ($i.AutomaticMetric -ne 'Enabled') { " $($i.InterfaceMetric)" })" } })
        'DNS policy rules'     = @(Get-DnsClientNrptRule | ForEach-Object { "$($_.Comment) $($_.Namespace) $($_.NameServers)" } | Sort-Object)
        'OfficeLink firewall'  = @(Get-NetFirewallRule -Group 'OfficeLink' -ErrorAction SilentlyContinue | ForEach-Object { $_.Name } | Sort-Object)
        'permanent routes'     = @(Get-NetRoute -PolicyStore PersistentStore -ErrorAction SilentlyContinue | ForEach-Object { "$($_.DestinationPrefix) $($_.NextHop)" } | Sort-Object)
        'tunnel routes (/1)'   = @(Get-NetRoute -ErrorAction SilentlyContinue | Where-Object { $_.DestinationPrefix -in '0.0.0.0/1', '128.0.0.0/1' } | ForEach-Object { "$($_.DestinationPrefix) $($_.InterfaceAlias)" } | Sort-Object)
    }
}

$baseline = Join-Path $Reports 'baseline.json'
$officeFile = Join-Path $Reports 'office-ip.txt'
if (-not $OfficeIp -and (Test-Path $officeFile)) { $OfficeIp = (Get-Content $officeFile -Raw).Trim() }
if (-not $OfficeIp) { $OfficeIp = (Read-Host 'Office public IP (shown by CHECK_OFFICE.bat on the office PC)').Trim() }
if ($OfficeIp -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { throw 'That is not an IPv4 address.' }
Set-Content $officeFile $OfficeIp

Say "OfficeLink village check: $Stage  ($(Get-Date -Format 'yyyy-MM-dd HH:mm'))  office IP $OfficeIp"
$exitNode = $false
try { $exitNode = [bool]((& tailscale status --json | ConvertFrom-Json).ExitNodeStatus) } catch { Say 'WARN  Tailscale status unavailable' }
Check 'Tailscale exit node is off' (-not $exitNode) $(if ($exitNode) { '(tray icon > Exit node > None; otherwise results mean nothing)' })
$stateFile = "$env:ProgramData\OfficeLink\state.json"

function Test-Restored {
    Check 'no routing session left' (-not (Test-Path $stateFile))
    Check 'no recovery task left' (-not (Get-ScheduledTask -TaskName $OfficeLinkTask -ErrorAction SilentlyContinue))
    if (Test-Path $baseline) {
        $before = Get-Content $baseline -Raw | ConvertFrom-Json
        $now = Get-Settings
        foreach ($key in $now.Keys) {
            $old = @($before.$key) -join ' | '
            $new = @($now[$key]) -join ' | '
            Check "$key as before" ($old -eq $new) $(if ($old -ne $new) { "before [$old] now [$new]" })
        }
    }
    else { Check 'baseline exists (run stage 1 first)' $false }
    $ip = Get-PublicIp @('-4')
    Check 'internet works without the office' ($ip -and $ip -ne $OfficeIp) "public IP $ip"
}

switch ($Stage) {
    'Before' {
        Check 'no earlier routing session' (-not (Test-Path $stateFile))
        $ip = Get-PublicIp @('-4')
        Check 'hotspot IP differs from office IP' ($ip -and $ip -ne $OfficeIp) "public IP $ip"
        if (-not $failed) { Get-Settings | ConvertTo-Json -Depth 4 | Set-Content $baseline -Encoding UTF8; Say 'Baseline saved.' }
    }
    'Apps' {
        $proxy = Get-PublicIp @('--socks5-hostname', "127.0.0.1:$SocksPort")
        Check 'request through the tunnel leaves from the office' ($proxy -eq $OfficeIp) "seen $proxy"
        $browser = Get-BrowserIp "socks5://127.0.0.1:$SocksPort"
        Check 'browser through the tunnel shows the office IP' ($browser -eq $OfficeIp) "seen $browser"
        $direct = Get-PublicIp @('-4')
        Check 'other programs still use the hotspot' ($direct -and $direct -ne $OfficeIp) "seen $direct"
        Check 'no routing changes in this mode' (-not (Test-Path $stateFile))
    }
    'Whole' {
        Check 'routing session is active' (Test-Path $stateFile)
        $direct = Get-PublicIp @('-4')
        Check 'ordinary request leaves from the office' ($direct -eq $OfficeIp) "seen $direct"
        $browser = Get-BrowserIp ''
        Check 'ordinary browser shows the office IP' ($browser -eq $OfficeIp) "seen $browser"
        $rule = @(Get-DnsClientNrptPolicy -Effective | Where-Object { $_.Namespace -eq '.' })
        Check 'all DNS names are forced to the tunnel resolvers' ($rule.Count -gt 0 -and "$($rule.NameServers)" -match '1\.1\.1\.1') "$($rule.NameServers)"
        foreach ($server in '1.1.1.1', '8.8.8.8') {
            $alias = (Find-NetRoute -RemoteIPAddress $server | Where-Object { $_.NextHop } | Select-Object -First 1).InterfaceAlias
            Check "DNS server $server is reached through the tunnel" ($alias -eq 'OfficeLink') "via $alias"
        }
        $six = & "$env:SystemRoot\System32\curl.exe" -s -6 --max-time 15 https://api64.ipify.org
        Check 'public IPv6 is blocked' (-not $six) "$six"
        Say 'Also run the extended test on dnsleaktest.com: no mobile-provider servers should appear.'
    }
    'After' { Test-Restored }
    'Crash' {
        if (-not (Test-Path $stateFile)) { throw 'Connect in "Full Tunnel" mode first.' }
        if ((Read-Host 'This ends OfficeLink Village abruptly. Type YES to continue') -ne 'YES') { return }
        Get-Process OfficeLinkVillage -ErrorAction Stop | Stop-Process -Force
        Say 'App ended. Waiting 30 seconds for automatic recovery...'
        Start-Sleep -Seconds 30
        Test-Restored
        if ($failed) { Say 'Run "OfficeLink Restore Network" on the desktop now.' }
    }
}
Say "$Stage finished: $failed failed."
$lines | Set-Content (Join-Path $Reports "village-$Stage.txt") -Encoding UTF8
Write-Host "Report: $Reports\village-$Stage.txt"
exit $failed
