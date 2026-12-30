# Rebuilds both Windows programs and the single distributable ZIP.
# Needs Python 3.10+ on the PC doing the build. The target PCs need nothing.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
Set-Location $root

function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed with exit code $LASTEXITCODE" }
}

if (-not (Test-Path .venv\Scripts\python.exe)) { Invoke-Checked python @('-m', 'venv', '.venv') }
$py = "$root\.venv\Scripts\python.exe"
Invoke-Checked $py @('-m', 'pip', 'install', '-q', '-r', 'Installer\requirements.txt')
if (-not (Test-Path Network\vendor\tun2socks.exe)) { & "$PSScriptRoot\get_vendor.ps1" }

Invoke-Checked $py @('-m', 'unittest', 'discover', '-s', 'Tests')

Set-Content -Path Core\officelink\_build.py -Encoding ascii -Value "BUILD = 'Built $(Get-Date -Format 'yyyy-MM-dd HH:mm') with $(& $py --version)'"

$common = @('-m', 'PyInstaller', '--noconfirm', '--clean', '--log-level', 'WARN', '--onedir', '--noconsole',
    '--paths', "$root\Core", '--collect-data', 'customtkinter', '--distpath', "$root\Release", '--workpath', "$root\build", '--specpath', "$root\build")
Invoke-Checked $py ($common + @('--name', 'OfficeLinkOffice', "$root\Office_PC\office_app.py"))
$village = $common + @('--name', 'OfficeLinkVillage')
foreach ($file in 'netlib.ps1', 'route_up.ps1', 'route_down.ps1', 'route_watch.ps1') { $village += @('--add-data', "$root\Network\$file;Network") }
foreach ($file in Get-ChildItem Network\vendor -File | Where-Object { $_.Extension -ne '.zip' }) {
    $village += @('--add-data', "$($file.FullName);Network\vendor")
}
Invoke-Checked $py ($village + @("$root\Village_PC\village_app.py"))

# Assemble the ZIP from an explicit list so settings, keys and caches can never slip in.
$stage = "$root\build\stage\OfficeLink_OLT"
if (Test-Path "$root\build\stage") { Remove-Item "$root\build\stage" -Recurse -Force }
New-Item -ItemType Directory -Force $stage, "$root\dist" | Out-Null
foreach ($item in 'Core', 'Office_PC', 'Village_PC', 'Network', 'Security', 'Installer', 'Tests', 'Documentation', 'Release') {
    Copy-Item $item $stage -Recurse
}
Copy-Item README.md, INSTALL_OFFICE.bat, INSTALL_VILLAGE.bat, RESTORE_NETWORK.bat, UNINSTALL.bat, CHECK_OFFICE.bat, CHECK_VILLAGE.bat $stage
Get-ChildItem $stage -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
Get-ChildItem "$stage\Network\vendor" | Where-Object { $_.PSIsContainer -or $_.Extension -eq '.zip' } | Remove-Item -Recurse -Force
$zip = "$root\dist\OfficeLink_OLT_1.0.2_COMPLETE.zip"
if (Test-Path $zip) { Remove-Item $zip }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory("$root\build\stage", $zip)
Write-Output "Built $zip"
