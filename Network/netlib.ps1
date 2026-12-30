# Shared by route_up.ps1, route_down.ps1 and route_watch.ps1.
# The "if not already defined" guards let the automated tests substitute fakes; the
# scripts are started with -NoProfile, so nothing is predefined in real use.

$OfficeLinkTask = 'OfficeLink Network Recovery'

if (-not (Get-Command Test-OfficeLinkAdmin -CommandType Function -ErrorAction SilentlyContinue)) {
    function Test-OfficeLinkAdmin {
        ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators')
    }
}

if (-not (Get-Command Get-OfficeLinkFolder -CommandType Function -ErrorAction SilentlyContinue)) {
    function Get-OfficeLinkFolder([string]$Name) { [Environment]::GetFolderPath($Name) }
}

# The saved state drives what gets deleted, and the recovery task runs a script from this
# folder as SYSTEM, so only administrators may write to it.
if (-not (Get-Command Protect-OfficeLinkFolder -CommandType Function -ErrorAction SilentlyContinue)) {
    function Protect-OfficeLinkFolder([string]$Path) {
        $admins = New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-544'
        $system = New-Object Security.Principal.SecurityIdentifier 'S-1-5-18'
        $users = New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-545'
        if (Test-Path -LiteralPath $Path) {
            $item = Get-Item -LiteralPath $Path -Force
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "$Path is a link; remove it first." }
            $owner = (Get-Acl -LiteralPath $Path).GetOwner([Security.Principal.SecurityIdentifier])
            if ($owner -ne $admins -and $owner -ne $system) { Remove-Item -LiteralPath $Path -Recurse -Force }
        }
        New-Item -ItemType Directory -Force $Path | Out-Null
        $acl = New-Object Security.AccessControl.DirectorySecurity
        $acl.SetOwner($admins)
        $acl.SetAccessRuleProtection($true, $false)
        foreach ($rule in @(@($admins, 'FullControl'), @($system, 'FullControl'), @($users, 'ReadAndExecute'))) {
            $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
                        $rule[0], $rule[1], 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
        }
        [IO.Directory]::SetAccessControl($Path, $acl)   # Set-Acl asks for extra privileges
    }
}

function Enter-RoutingLock {
    $mutex = New-Object Threading.Mutex($false, 'Global\OfficeLinkRouting')
    try { if (-not $mutex.WaitOne(120000)) { throw 'Another OfficeLink network change is still running.' } }
    catch [Threading.AbandonedMutexException] { }   # previous holder was killed; we own it now
    return $mutex
}

function Exit-RoutingLock($Mutex) { $Mutex.ReleaseMutex(); $Mutex.Dispose() }

function Get-StateFile([string]$StateDir) { Join-Path $StateDir 'state.json' }

function Save-State([string]$StateDir, $State) {
    $file = Get-StateFile $StateDir
    $State | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath "$file.tmp" -Encoding UTF8
    Move-Item -LiteralPath "$file.tmp" -Destination $file -Force
}

function Get-BootStamp { (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime().ToString('yyyyMMddHHmmss') }

function Get-ProcessStamp([int]$Id) {
    $process = Get-Process -Id $Id -ErrorAction SilentlyContinue
    if ($process) { $process.StartTime.ToUniversalTime().ToString('yyyyMMddHHmmss') } else { '' }
}

# A session is stale when the PC has restarted or the program that made it is gone.
function Test-Stale($State) {
    if ("$($State.boot)" -ne (Get-BootStamp)) { return $true }
    return (Get-ProcessStamp ([int]$State.owner.pid)) -ne "$($State.owner.start)"
}

# Statically configured DNS servers only; an empty list means "automatic".
function Get-StaticDns([string]$Guid, [string]$Stack) {
    $key = "HKLM:\SYSTEM\CurrentControlSet\Services\$Stack\Parameters\Interfaces\$Guid"
    $value = (Get-ItemProperty -Path $key -Name NameServer -ErrorAction SilentlyContinue).NameServer
    return @("$value" -split '[ ,]+' | Where-Object { $_ })
}

function Get-AdapterSnapshot([string]$Name) {
    $adapter = Get-NetAdapter -Name $Name -ErrorAction Stop
    $interface = Get-NetIPInterface -InterfaceAlias $Name -AddressFamily IPv4 -ErrorAction Stop
    return @{
        name       = $Name
        guid       = "$($adapter.InterfaceGuid)"
        index      = [int]$adapter.ifIndex
        metric     = [int]$interface.InterfaceMetric
        autoMetric = "$($interface.AutomaticMetric)"
        dhcp       = "$($interface.Dhcp)"
        addresses  = @(Get-NetIPAddress -InterfaceAlias $Name -AddressFamily IPv4 -ErrorAction SilentlyContinue |
                ForEach-Object { @{ address = "$($_.IPAddress)"; prefix = [int]$_.PrefixLength } })
        dns4       = @(Get-StaticDns "$($adapter.InterfaceGuid)" 'Tcpip')
        dns6       = @(Get-StaticDns "$($adapter.InterfaceGuid)" 'Tcpip6')
    }
}
