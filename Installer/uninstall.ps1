# Removes OfficeLink, its firewall rules and any routing changes. Settings are kept
# unless -RemoveSettings is given.
param([switch]$RemoveSettings)
$ErrorActionPreference = 'SilentlyContinue'
$netlib = @("$PSScriptRoot\netlib.ps1", "$PSScriptRoot\..\Network\netlib.ps1") | Where-Object { Test-Path $_ } | Select-Object -First 1
. $netlib
$ErrorActionPreference = 'SilentlyContinue'
if (-not (Test-OfficeLinkAdmin)) {
    $arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    if ($RemoveSettings) { $arguments += ' -RemoveSettings' }
    Start-Process powershell -Verb RunAs -ArgumentList $arguments
    return
}

Get-Process OfficeLinkOffice, OfficeLinkVillage | Stop-Process -Force
Start-Sleep -Seconds 2
$down = @("$PSScriptRoot\route_down.ps1", "$PSScriptRoot\..\Network\route_down.ps1") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($down) { & $down }
if ($LASTEXITCODE) { Write-Output 'The network could not be fully restored, so nothing else was removed. Restart and try again.'; Read-Host 'Press Enter to close'; return }
Get-NetFirewallRule -Group 'OfficeLink Gateway' | Remove-NetFirewallRule
foreach ($role in 'Office', 'Village') {
    foreach ($folder in 'CommonDesktopDirectory', 'CommonPrograms', 'CommonStartup') {
        Remove-Item (Join-Path (Get-OfficeLinkFolder $folder) "OfficeLink $role.lnk") -Force
    }
}
Remove-Item (Join-Path (Get-OfficeLinkFolder 'CommonDesktopDirectory') 'OfficeLink Restore Network.lnk') -Force
Remove-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name OfficeLinkVillage
if ($RemoveSettings) { Remove-Item "$env:APPDATA\OfficeLink" -Recurse -Force }
Set-Location $env:TEMP
Remove-Item "$env:ProgramFiles\OfficeLink OLT" -Recurse -Force
Remove-Item "$env:ProgramData\OfficeLink" -Recurse -Force
Write-Output 'OfficeLink removed.'
Read-Host 'Press Enter to close'
