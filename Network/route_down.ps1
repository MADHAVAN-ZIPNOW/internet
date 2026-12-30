# Restores normal networking. Safe to run at any time, any number of times.
# Removes only what state.json says OfficeLink created. Needs an administrator.
#   -IfStale  do nothing while the session's program is still running (boot recovery)
#   -Session  act only on this session (crash watcher)
# Exit code 1 means something could not be restored; state.json is kept for a retry.
param(
    [switch]$IfStale,
    [string]$Session = '',
    [string]$StateDir = "$env:ProgramData\OfficeLink"
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\netlib.ps1"
if (-not (Test-OfficeLinkAdmin)) { Write-Output 'Please run as Administrator.'; exit 1 }

$problems = New-Object Collections.ArrayList
function Invoke-Step([string]$What, [scriptblock]$Action) {
    try { & $Action } catch { [void]$problems.Add("${What}: $($_.Exception.Message)") }
}

$lock = Enter-RoutingLock
$code = 0
try {
    $file = Get-StateFile $StateDir
    $state = $null
    $damaged = $false
    if (Test-Path -LiteralPath $file) {
        try { $state = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json } catch { }
        if (-not $state -or $state.version -ne 2) { $state = $null; $damaged = $true }
    }
    if ($Session -and -not $damaged -and (-not $state -or $state.session -ne $Session)) { exit 0 }
    if ($IfStale -and $state -and -not (Test-Stale $state)) { exit 0 }

    # DNS policy rule and IPv6 block survive reboots. Matched by this session's unique
    # tag; without a readable state, by the exact formats only OfficeLink writes.
    Invoke-Step 'DNS rule' {
        Get-DnsClientNrptRule | Where-Object {
            if ($state) { $_.Comment -eq $state.nrptComment } else { $_.Comment -cmatch '^OfficeLink(:[0-9a-f]{32})?$' }
        } | ForEach-Object { Remove-DnsClientNrptRule -Name $_.Name -Force }
    }
    Invoke-Step 'IPv6 block' {
        Get-NetFirewallRule -Group 'OfficeLink' -ErrorAction SilentlyContinue | Where-Object {
            if ($state) { $_.Name -eq $state.firewallName }
            else { $_.Direction -eq 'Outbound' -and $_.DisplayName -eq 'OfficeLink block public IPv6' }
        } | ForEach-Object { Remove-NetFirewallRule -Name $_.Name }
    }

    # Routes are memory-only: after a restart they are already gone, and whatever
    # exists now is not ours.
    if ($state -and "$($state.boot)" -eq (Get-BootStamp)) {
        foreach ($route in @($state.routes)) {
            Invoke-Step "route $($route.prefix)" {
                Get-NetRoute -DestinationPrefix $route.prefix -InterfaceIndex $route.index -ErrorAction SilentlyContinue |
                    Where-Object { $_.NextHop -eq $route.nextHop } |
                    ForEach-Object { Remove-NetRoute -DestinationPrefix $route.prefix -InterfaceIndex $route.index -NextHop $route.nextHop -Confirm:$false }
            }
        }
    }

    # Put the adapter's own settings back, only if it is still the very same adapter.
    if ($state) {
        $name = $state.adapter.name
        $present = Get-NetAdapter -Name $name -ErrorAction SilentlyContinue
        if ($present -and "$($present.InterfaceGuid)" -eq $state.adapter.guid) {
            Invoke-Step 'adapter address' {
                if ($state.addedAddress -and (Get-NetIPAddress -InterfaceAlias $name -IPAddress $state.addedAddress -ErrorAction SilentlyContinue)) {
                    Remove-NetIPAddress -InterfaceAlias $name -IPAddress $state.addedAddress -Confirm:$false
                }
                Set-NetIPInterface -InterfaceAlias $name -AddressFamily IPv4 -Dhcp $state.adapter.dhcp
            }
            Invoke-Step 'adapter metric' {
                if ($state.adapter.autoMetric -eq 'Enabled') {
                    Set-NetIPInterface -InterfaceAlias $name -AddressFamily IPv4 -AutomaticMetric Enabled
                }
                else { Set-NetIPInterface -InterfaceAlias $name -AddressFamily IPv4 -InterfaceMetric $state.adapter.metric }
            }
            Invoke-Step 'adapter DNS' {
                Set-DnsClientServerAddress -InterfaceAlias $name -ResetServerAddresses
                $servers = @(@($state.adapter.dns4) + @($state.adapter.dns6) | Where-Object { $_ })
                if ($servers.Count) { Set-DnsClientServerAddress -InterfaceAlias $name -ServerAddresses $servers }
            }
        }
    }
    elseif (Get-NetAdapter -Name 'OfficeLink' -ErrorAction SilentlyContinue) {
        foreach ($prefix in '0.0.0.0/1', '128.0.0.0/1') {
            Invoke-Step "route $prefix" {
                Get-NetRoute -DestinationPrefix $prefix -InterfaceAlias 'OfficeLink' -ErrorAction SilentlyContinue |
                    ForEach-Object { Remove-NetRoute -DestinationPrefix $prefix -InterfaceAlias 'OfficeLink' -Confirm:$false }
            }
        }
    }

    if ($problems.Count) {
        $code = 1
        Write-Output "Restore incomplete (will be retried). $($problems -join '; ')"
    }
    else {
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force }
        if (Get-ScheduledTask -TaskName $OfficeLinkTask -ErrorAction SilentlyContinue) {
            Invoke-Step 'recovery task' { Unregister-ScheduledTask -TaskName $OfficeLinkTask -Confirm:$false }
        }
        Clear-DnsClientCache
        Write-Output 'Normal networking restored.'
    }
}
finally { Exit-RoutingLock $lock }
exit $code
