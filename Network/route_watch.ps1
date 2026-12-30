# Hidden helper started by route_up.ps1. If the village app exits or is killed while its
# routing session is still in place, restore the network. Ends by itself after a normal
# disconnect.
param(
    [Parameter(Mandatory = $true)][int]$OwnerPid,
    [Parameter(Mandatory = $true)][string]$Session,
    [string]$StateDir = "$env:ProgramData\OfficeLink"
)
. "$PSScriptRoot\netlib.ps1"
$file = Get-StateFile $StateDir
$started = Get-ProcessStamp $OwnerPid

while ($started -and (Get-ProcessStamp $OwnerPid) -eq $started) {
    Start-Sleep -Seconds 2
    try { $current = (Get-Content -LiteralPath $file -Raw -ErrorAction Stop | ConvertFrom-Json).session }
    catch { if (Test-Path -LiteralPath $file) { continue }; exit 0 }
    if ($current -ne $Session) { exit 0 }
}

foreach ($attempt in 1..6) {
    & "$PSScriptRoot\route_down.ps1" -Session $Session -StateDir $StateDir | Out-Null
    if ($LASTEXITCODE -eq 0) { exit 0 }
    Start-Sleep -Seconds 10
}
exit 1
