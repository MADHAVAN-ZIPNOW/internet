# Checks the office PC. Reads only; changes nothing. The report contains no keys or codes.
param(
    [int]$Port = 0,
    [string]$Reports = "$([Environment]::GetFolderPath('Desktop'))\OfficeLink-reports"
)
$ErrorActionPreference = 'SilentlyContinue'
New-Item -ItemType Directory -Force $Reports | Out-Null
if (-not $Port) {
    $Port = 8765
    $settings = Get-Content "$env:APPDATA\OfficeLink\office\settings.json" -Raw | ConvertFrom-Json
    if ($settings.port) { $Port = [int]$settings.port }
}
$lines = New-Object Collections.ArrayList
$failed = 0
function Say([string]$Text) { Write-Host $Text; [void]$lines.Add($Text) }
function Check([string]$What, [bool]$Passed, [string]$Detail = '') {
    if (-not $Passed) { $script:failed++ }
    Say ("{0}  {1}  {2}" -f $(if ($Passed) { 'PASS' } else { 'FAIL' }), $What, $Detail)
}

Say "OfficeLink office check  ($(Get-Date -Format 'yyyy-MM-dd HH:mm'))  $env:COMPUTERNAME"
Check 'program installed' (Test-Path "$env:ProgramFiles\OfficeLink OLT\Office\OfficeLinkOffice.exe")
$listen = Get-NetTCPConnection -LocalPort $Port -State Listen | Select-Object -First 1
$owner = (Get-Process -Id $listen.OwningProcess).ProcessName
Check "gateway listening on port $Port" ($owner -in 'OfficeLinkOffice', 'python', 'pythonw') "owner: $owner"
$rule = Get-NetFirewallRule -Group 'OfficeLink Gateway' | Where-Object { $_.Enabled -eq 'True' }
Check 'firewall rule present' ([bool]$rule) "$(($rule | Get-NetFirewallAddressFilter).RemoteAddress)"
$tailscale = "$(& tailscale ip -4)".Trim()
Check 'Tailscale connected' ($tailscale -like '100.*') $tailscale
$sleep = (powercfg /query SCHEME_CURRENT SUB_SLEEP STANDBYIDLE | Select-String 'AC Power Setting Index') -replace '.*:\s*', ''
Check 'sleep on mains power is Never' ([int]"$sleep" -eq 0) "seconds: $([int]"$sleep")"
$ip = "$(& "$env:SystemRoot\System32\curl.exe" -s -4 --max-time 25 https://api.ipify.org)"
Check 'office internet works' ($ip -match '^\d{1,3}(\.\d{1,3}){3}$')
Say ""
Say "OFFICE PUBLIC IP (type this on the village laptop): $ip"
Say "Office check finished: $failed failed."
$lines | Set-Content (Join-Path $Reports 'office.txt') -Encoding UTF8
Write-Host "Report: $Reports\office.txt"
