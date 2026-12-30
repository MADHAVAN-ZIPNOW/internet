# TEST ONLY. Runs install.ps1 / uninstall.ps1 with every system location redirected into
# -Box and every system-changing command replaced. Nothing is installed on this PC.
param([string]$Box, [string]$Script, [string]$Role)
$env:ProgramFiles = "$Box\ProgramFiles"; $env:ProgramData = "$Box\ProgramData"; $env:APPDATA = "$Box\AppData"
$global:Box = $Box
function global:Test-OfficeLinkAdmin { $true }
function global:Get-OfficeLinkFolder($Name) { $path = "$global:Box\$Name"; New-Item -ItemType Directory -Force $path | Out-Null; $path }
function global:Read-Host { }
function global:Get-Process { }
function global:Stop-Process { }
function global:Remove-ItemProperty { }
function global:Start-Sleep { }
function global:Clear-DnsClientCache { }
function global:Get-DnsClientNrptRule { }
function global:Get-NetAdapter { [CmdletBinding()] param($Name) }
function global:Get-ScheduledTask { [CmdletBinding()] param($TaskName) }
function global:Get-NetFirewallRule { [CmdletBinding()] param($Group) if (Test-Path "$global:Box\firewall\rule.txt") { if ($Group -eq 'OfficeLink Gateway') { 'rule' } } }
function global:Remove-NetFirewallRule { param([Parameter(ValueFromPipeline = $true)]$InputObject) process { Remove-Item "$global:Box\firewall\rule.txt" } }
function global:New-NetFirewallRule {
    param($DisplayName, $Group, $Direction, $Action, $Protocol, $LocalPort, $RemoteAddress, $Program)
    New-Item -ItemType Directory -Force "$global:Box\firewall" | Out-Null
    Set-Content "$global:Box\firewall\rule.txt" "$Direction $Action $Protocol $LocalPort $RemoteAddress" -Encoding UTF8
}
$splat = @{}
if ($Role) { $splat.Role = $Role }
& "$Box\pkg\Installer\$Script" @splat
