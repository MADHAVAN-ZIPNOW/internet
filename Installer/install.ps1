# Installs OfficeLink on this PC. Asks for administrator rights by itself.
param(
    [Parameter(Mandatory = $true)][ValidateSet('Office', 'Village')][string]$Role,
    [int]$Port = 8765,
    [switch]$AllowInternet   # office only: also accept connections that do not come from Tailscale
)
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path $PSScriptRoot) 'Network\netlib.ps1')
if (-not (Test-OfficeLinkAdmin)) {
    $arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Role $Role -Port $Port"
    if ($AllowInternet) { $arguments += ' -AllowInternet' }
    Start-Process powershell -Verb RunAs -ArgumentList $arguments
    return
}

try {
    $name = "OfficeLink$Role"
    $source = Join-Path (Split-Path $PSScriptRoot) "Release\$name"
    if (-not (Test-Path "$source\$name.exe")) { throw "Missing $source\$name.exe. Extract the whole ZIP first." }
    if (Get-Process $name -ErrorAction SilentlyContinue) { throw "Close OfficeLink $Role first, then run this again." }
    $target = "$env:ProgramFiles\OfficeLink OLT\$Role"
    if (Test-Path $target) { Remove-Item $target -Recurse -Force }
    New-Item -ItemType Directory -Force $target | Out-Null
    Copy-Item "$source\*" $target -Recurse
    Get-ChildItem $target -Recurse -File | Unblock-File
    Copy-Item "$PSScriptRoot\uninstall.ps1", "$(Split-Path $PSScriptRoot)\Network\route_down.ps1", "$(Split-Path $PSScriptRoot)\Network\netlib.ps1" "$env:ProgramFiles\OfficeLink OLT" -Force

    $shell = New-Object -ComObject WScript.Shell
    function New-Link($Folder) {
        $link = $shell.CreateShortcut((Join-Path $Folder "OfficeLink $Role.lnk"))
        $link.TargetPath = "$target\$name.exe"
        $link.WorkingDirectory = $target
        $link.Save()
    }
    New-Link (Get-OfficeLinkFolder 'CommonDesktopDirectory')
    New-Link (Get-OfficeLinkFolder 'CommonPrograms')

    if ($Role -eq 'Village') {
        # A recovery launcher that stays even if the extracted ZIP is deleted.
        $restore = "$env:ProgramFiles\OfficeLink OLT\Restore Network.bat"
        $line = 'powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -ArgumentList ' +
            "'-NoExit -NoProfile -ExecutionPolicy Bypass -File \`"%~dp0route_down.ps1\`"'" + '"'
        Set-Content -LiteralPath $restore -Value '@echo off', $line -Encoding ASCII
        $link = $shell.CreateShortcut((Join-Path (Get-OfficeLinkFolder 'CommonDesktopDirectory') 'OfficeLink Restore Network.lnk'))
        $link.TargetPath = $restore
        $link.Save()
    }

    if ($Role -eq 'Office') {
        Get-NetFirewallRule -Group 'OfficeLink Gateway' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        $from = if ($AllowInternet) { 'Any' } else { '100.64.0.0/10' }
        New-NetFirewallRule -DisplayName 'OfficeLink Gateway' -Group 'OfficeLink Gateway' -Direction Inbound `
            -Action Allow -Protocol TCP -LocalPort $Port -RemoteAddress $from -Program "$target\$name.exe" | Out-Null
        New-Link (Get-OfficeLinkFolder 'CommonStartup')   # start when someone signs in
        Write-Output "Firewall: TCP $Port allowed from $from. OfficeLink Office starts at sign-in."
    }
    Write-Output "OfficeLink $Role installed. Use the 'OfficeLink $Role' desktop shortcut."
}
catch {
    Write-Output "INSTALL FAILED: $($_.Exception.Message)"
}
Read-Host 'Press Enter to close'
