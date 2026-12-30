# Sends all traffic into the OfficeLink (Wintun) adapter. Run by the village app after the
# tunnel has been verified.
#
# Order matters: everything about to change is written to state.json and the recovery
# helpers are armed BEFORE the first change, so a failure or power cut at any later point
# can be undone by route_down.ps1.
param(
    [string]$Adapter = 'OfficeLink',
    [Parameter(Mandatory = $true)][string]$ServerIp,
    [Parameter(Mandatory = $true)][int]$OwnerPid,
    [string[]]$Dns = @('1.1.1.1', '8.8.8.8'),
    [string]$StateDir = "$env:ProgramData\OfficeLink"
)
# -File passes "a,b" as one string.
$Dns = @($Dns -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\netlib.ps1"
if (-not (Test-OfficeLinkAdmin)) { Write-Output 'Please run as Administrator.'; exit 1 }

$lock = Enter-RoutingLock
$journalled = $false
$code = 0
try {
    $found = $false
    foreach ($i in 1..40) {
        # A new adapter appears slightly before its IPv4 settings are ready.
        if ((Get-NetAdapter -Name $Adapter -ErrorAction SilentlyContinue) -and
            (Get-NetIPInterface -InterfaceAlias $Adapter -AddressFamily IPv4 -ErrorAction SilentlyContinue)) { $found = $true; break }
        Start-Sleep -Milliseconds 250
    }
    if (-not $found) { throw "Virtual adapter '$Adapter' did not appear." }
    Protect-OfficeLinkFolder $StateDir
    if (Test-Path -LiteralPath (Get-StateFile $StateDir)) {
        throw 'An earlier session has not been restored yet. Run RESTORE_NETWORK.bat.'
    }

    $original = Get-AdapterSnapshot $Adapter
    $session = [guid]::NewGuid().ToString('N')

    # A direct (non-Tailscale) office address must keep using the real network card,
    # otherwise the tunnel would try to travel inside itself. An existing route is left alone.
    $hostRoute = $null
    $octets = $ServerIp.Split('.')
    $isTailscale = $octets[0] -eq '100' -and [int]$octets[1] -ge 64 -and [int]$octets[1] -le 127
    if (-not $isTailscale -and $octets[0] -ne '127') {
        $best = Find-NetRoute -RemoteIPAddress $ServerIp | Where-Object { $_.NextHop } | Select-Object -First 1
        if (-not $best) { throw "No route to the office address $ServerIp." }
        $existing = Get-NetRoute -DestinationPrefix "$ServerIp/32" -ErrorAction SilentlyContinue
        if ($best.NextHop -ne '0.0.0.0' -and -not $existing) {
            $hostRoute = @{ prefix = "$ServerIp/32"; index = [int]$best.InterfaceIndex; nextHop = "$($best.NextHop)" }
        }
    }

    $routes = @()
    foreach ($prefix in '0.0.0.0/1', '128.0.0.0/1') {
        if (-not (Get-NetRoute -DestinationPrefix $prefix -InterfaceIndex $original.index -ErrorAction SilentlyContinue)) {
            $routes += @{ prefix = $prefix; index = $original.index; nextHop = '0.0.0.0' }
        }
    }
    if ($hostRoute) { $routes = @($hostRoute) + $routes }

    $state = @{
        version      = 2
        session      = $session
        adapter      = $original
        addedAddress = if (@($original.addresses | Where-Object { $_.address -eq '10.77.0.2' }).Count) { '' } else { '10.77.0.2' }
        routes       = @($routes)
        nrptComment  = "OfficeLink:$session"
        firewallName = "OfficeLink-$session-IPv6"
        owner        = @{ pid = $OwnerPid; start = (Get-ProcessStamp $OwnerPid) }
        boot         = (Get-BootStamp)
    }
    Save-State $StateDir $state
    $journalled = $true

    # Reboot or power cut: restore at the next start-up or sign-in.
    Copy-Item "$PSScriptRoot\netlib.ps1", "$PSScriptRoot\route_down.ps1" $StateDir -Force
    $powershell = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    $arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$StateDir\route_down.ps1`" -IfStale -StateDir `"$StateDir`""
    Register-ScheduledTask -TaskName $OfficeLinkTask -Force `
        -Action (New-ScheduledTaskAction -Execute $powershell -Argument $arguments) `
        -Trigger @((New-ScheduledTaskTrigger -AtStartup), (New-ScheduledTaskTrigger -AtLogOn)) `
        -Principal (New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest) `
        -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable) | Out-Null

    # App crash or "End task": a separate hidden process waits and restores.
    Start-Process -FilePath $powershell -WindowStyle Hidden -ArgumentList ("-NoProfile -NonInteractive -ExecutionPolicy Bypass " +
        "-File `"$PSScriptRoot\route_watch.ps1`" -OwnerPid $OwnerPid -Session $session -StateDir `"$StateDir`"")

    if ($state.addedAddress) {
        New-NetIPAddress -InterfaceAlias $Adapter -IPAddress $state.addedAddress -PrefixLength 24 -PolicyStore ActiveStore | Out-Null
    }
    Set-NetIPInterface -InterfaceAlias $Adapter -AddressFamily IPv4 -InterfaceMetric 1
    Set-DnsClientServerAddress -InterfaceAlias $Adapter -ServerAddresses $Dns

    # Two /1 routes beat the normal default route without deleting or changing it.
    foreach ($route in $state.routes) {
        New-NetRoute -DestinationPrefix $route.prefix -InterfaceIndex $route.index -NextHop $route.nextHop -RouteMetric 1 -PolicyStore ActiveStore | Out-Null
    }

    # Force every DNS lookup to a resolver that is reached through the tunnel.
    Add-DnsClientNrptRule -Namespace '.' -NameServers $Dns -Comment $state.nrptComment

    # IPv6 is not carried by the tunnel, so block public IPv6 instead of letting it leak.
    New-NetFirewallRule -Name $state.firewallName -DisplayName 'OfficeLink block public IPv6' -Group 'OfficeLink' `
        -Direction Outbound -Action Block -RemoteAddress '2000::/3' | Out-Null

    Clear-DnsClientCache
    Write-Output 'OK'
}
catch {
    $reason = $_.Exception.Message
    $code = 1
    if ($journalled) {
        $result = & "$PSScriptRoot\route_down.ps1" -StateDir $StateDir
        Write-Output "Routing failed: $reason"
        Write-Output $result
    }
    else { Write-Output "Routing failed, nothing was changed: $reason" }
}
finally { Exit-RoutingLock $lock }
exit $code
