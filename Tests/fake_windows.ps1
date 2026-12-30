# TEST ONLY. Runs one of the real Network\ scripts against a pretend Windows network kept
# in a JSON file: every networking cmdlet the scripts call is replaced by a function here.
# Nothing on the real computer's network is read or changed.
param([Parameter(Mandatory = $true)][string]$World, [Parameter(Mandatory = $true)][string]$Script)
$global:WorldFile = $World

function global:Read-World {
    foreach ($try in 1..50) {
        try { return (Get-Content -LiteralPath $global:WorldFile -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop) }
        catch { [Threading.Thread]::Sleep(20) }
    }
    throw 'cannot read the test world'
}
function global:Write-World($w) { $w | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $global:WorldFile -Encoding UTF8 }

# Every change goes through here, so a test can make the Nth change (or a named one) fail.
function global:Edit-World([string]$What, [scriptblock]$Change) {
    $w = Read-World
    $w.mutations = [int]$w.mutations + 1
    if ($w.mutations -eq $w.failAt -or $What -eq $w.failOn) { Write-World $w; throw "injected failure in $What" }
    & $Change $w
    Write-World $w
}

function global:Test-OfficeLinkAdmin { $true }
function global:Protect-OfficeLinkFolder($Path) { New-Item -ItemType Directory -Force $Path | Out-Null }
function global:Start-Sleep { [Threading.Thread]::Sleep(50) }
function global:Clear-DnsClientCache { }
function global:Get-CimInstance { [pscustomobject]@{ LastBootUpTime = [datetime]::Parse((Read-World).boot) } }
function global:Get-Process {
    [CmdletBinding()] param($Id)
    $start = (Read-World).alive."$Id"
    if ($start) { [pscustomobject]@{ StartTime = [datetime]::Parse($start) } } else { Write-Error 'no such process' }
}
function global:Start-Process { param($FilePath, $WindowStyle, $ArgumentList) Edit-World 'Start-Process' { param($w) $w.watchers = @($w.watchers) + "$ArgumentList" } }

function global:Get-NetAdapter {
    [CmdletBinding()] param($Name)
    $a = (Read-World).adapters.$Name
    if ($a) { [pscustomobject]@{ InterfaceGuid = $a.guid; ifIndex = $a.index } } else { Write-Error "no adapter $Name" }
}
function global:Get-ItemProperty {
    [CmdletBinding()] param($Path, $Name)
    $six = $Path -match 'Tcpip6'
    foreach ($a in (Read-World).adapters.PSObject.Properties.Value) {
        if ($Path.EndsWith($a.guid)) { [pscustomobject]@{ NameServer = (@($(if ($six) { $a.dns6 } else { $a.dns4 })) -join ',') } }
    }
}
function global:Get-NetIPInterface {
    [CmdletBinding()] param($InterfaceAlias, $AddressFamily)
    $a = (Read-World).adapters.$InterfaceAlias
    [pscustomobject]@{ InterfaceMetric = $a.metric; AutomaticMetric = $a.autoMetric; Dhcp = $a.dhcp }
}
function global:Set-NetIPInterface {
    [CmdletBinding()] param($InterfaceAlias, $AddressFamily, $InterfaceMetric, $AutomaticMetric, $Dhcp)
    $bound = $PSBoundParameters
    Edit-World 'Set-NetIPInterface' {
        param($w)
        $a = $w.adapters.$InterfaceAlias
        if ($bound.ContainsKey('InterfaceMetric')) { $a.metric = [int]$InterfaceMetric; $a.autoMetric = 'Disabled' }
        if ($bound.ContainsKey('AutomaticMetric')) { $a.autoMetric = "$AutomaticMetric"; if ("$AutomaticMetric" -eq 'Enabled') { $a.metric = $a.defaultMetric } }
        if ($bound.ContainsKey('Dhcp')) { $a.dhcp = "$Dhcp" }
    }
}
function global:Get-NetIPAddress {
    [CmdletBinding()] param($InterfaceAlias, $AddressFamily, $IPAddress)
    $found = @((Read-World).adapters.$InterfaceAlias.addresses | Where-Object { $_ -and (-not $IPAddress -or $_.address -eq $IPAddress) })
    if (-not $found.Count) { Write-Error 'no address'; return }
    $found | ForEach-Object { [pscustomobject]@{ IPAddress = $_.address; PrefixLength = $_.prefix } }
}
function global:New-NetIPAddress {
    [CmdletBinding()] param($InterfaceAlias, $IPAddress, $PrefixLength, $PolicyStore)
    Edit-World 'New-NetIPAddress' {
        param($w)
        $a = $w.adapters.$InterfaceAlias
        $a.addresses = @(@($a.addresses) + [pscustomobject]@{ address = $IPAddress; prefix = $PrefixLength } | Where-Object { $_ })
        $a.dhcp = 'Disabled'   # as on real Windows
    }
}
function global:Remove-NetIPAddress {
    [CmdletBinding(SupportsShouldProcess = $true)] param($InterfaceAlias, $IPAddress)
    Edit-World 'Remove-NetIPAddress' { param($w) $a = $w.adapters.$InterfaceAlias; $a.addresses = @($a.addresses | Where-Object { $_.address -ne $IPAddress }) }
}
function global:Set-DnsClientServerAddress {
    [CmdletBinding()] param($InterfaceAlias, $ServerAddresses, [switch]$ResetServerAddresses)
    Edit-World 'Set-DnsClientServerAddress' {
        param($w)
        $a = $w.adapters.$InterfaceAlias
        if ($ResetServerAddresses) { $a.dns4 = @(); $a.dns6 = @() }
        else {
            $four = @($ServerAddresses | Where-Object { $_ -notmatch ':' }); $six = @($ServerAddresses | Where-Object { $_ -match ':' })
            if ($four.Count) { $a.dns4 = $four }
            if ($six.Count) { $a.dns6 = $six }
        }
    }
}

function global:Find-NetRoute { param($RemoteIPAddress) [pscustomobject]@{ IPAddress = 'local' }; [pscustomobject]@{ NextHop = '192.168.1.1'; InterfaceIndex = 7 } }
function global:Get-NetRoute {
    [CmdletBinding()] param($DestinationPrefix, $InterfaceIndex, $InterfaceAlias)
    $w = Read-World
    if ($InterfaceAlias) { $InterfaceIndex = $w.adapters.$InterfaceAlias.index }
    $found = @($w.routes | Where-Object { $_.prefix -eq $DestinationPrefix -and ($null -eq $InterfaceIndex -or $_.index -eq $InterfaceIndex) })
    if (-not $found.Count) { Write-Error 'no route'; return }
    $found | ForEach-Object { [pscustomobject]@{ DestinationPrefix = $_.prefix; InterfaceIndex = $_.index; NextHop = $_.nextHop } }
}
function global:New-NetRoute {
    [CmdletBinding()] param($DestinationPrefix, $InterfaceIndex, $NextHop, $RouteMetric, $PolicyStore)
    Edit-World "New-NetRoute" { param($w) $w.routes = @($w.routes) + [pscustomobject]@{ prefix = $DestinationPrefix; index = $InterfaceIndex; nextHop = $NextHop } }
}
function global:Remove-NetRoute {
    [CmdletBinding(SupportsShouldProcess = $true)] param($DestinationPrefix, $InterfaceIndex, $InterfaceAlias, $NextHop)
    Edit-World 'Remove-NetRoute' {
        param($w)
        if ($InterfaceAlias) { $InterfaceIndex = $w.adapters.$InterfaceAlias.index }
        $w.routes = @($w.routes | Where-Object { -not ($_.prefix -eq $DestinationPrefix -and $_.index -eq $InterfaceIndex -and (-not $NextHop -or $_.nextHop -eq $NextHop)) })
    }
}

function global:Get-DnsClientNrptRule { (Read-World).nrpt | Where-Object { $_ } }
function global:Add-DnsClientNrptRule {
    param($Namespace, $NameServers, $Comment)
    Edit-World 'Add-DnsClientNrptRule' { param($w) $w.nrpt = @($w.nrpt) + [pscustomobject]@{ Name = [guid]::NewGuid().ToString(); Comment = $Comment } }
}
function global:Remove-DnsClientNrptRule {
    param($Name, [switch]$Force)
    Edit-World 'Remove-DnsClientNrptRule' { param($w) $w.nrpt = @($w.nrpt | Where-Object { $_.Name -ne $Name }) }
}
function global:Get-NetFirewallRule {
    [CmdletBinding()] param($Group)
    (Read-World).firewall | Where-Object { $_.Group -eq $Group }
}
function global:New-NetFirewallRule {
    param($Name, $DisplayName, $Group, $Direction, $Action, $RemoteAddress)
    Edit-World 'New-NetFirewallRule' { param($w) $w.firewall = @($w.firewall) + [pscustomobject]@{ Name = $Name; DisplayName = $DisplayName; Group = $Group; Direction = $Direction } }
}
function global:Remove-NetFirewallRule {
    param($Name)
    Edit-World 'Remove-NetFirewallRule' { param($w) $w.firewall = @($w.firewall | Where-Object { $_.Name -ne $Name }) }
}

function global:New-ScheduledTaskAction { param($Execute, $Argument) "$Argument" }
function global:New-ScheduledTaskTrigger { param([switch]$AtStartup, [switch]$AtLogOn) 'trigger' }
function global:New-ScheduledTaskPrincipal { param($UserId, $LogonType, $RunLevel) "$UserId" }
function global:New-ScheduledTaskSettingsSet { param([switch]$AllowStartIfOnBatteries, [switch]$DontStopIfGoingOnBatteries, [switch]$StartWhenAvailable) 'settings' }
function global:Register-ScheduledTask {
    param($TaskName, $Action, $Trigger, $Principal, $Settings, [switch]$Force)
    Edit-World 'Register-ScheduledTask' { param($w) $w.tasks = @(@{ name = $TaskName; user = $Principal; arguments = $Action }) }
}
function global:Get-ScheduledTask { [CmdletBinding()] param($TaskName) (Read-World).tasks | Where-Object { $_.name -eq $TaskName } }
function global:Unregister-ScheduledTask {
    [CmdletBinding(SupportsShouldProcess = $true)] param($TaskName)
    Edit-World 'Unregister-ScheduledTask' { param($w) $w.tasks = @($w.tasks | Where-Object { $_.name -ne $TaskName }) }
}

$splat = @{}
($env:OL_TEST_ARGS | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $splat[$_.Name] = $_.Value }
$global:LASTEXITCODE = 0
& (Join-Path (Split-Path $PSScriptRoot) "Network\$Script") @splat
exit $global:LASTEXITCODE
