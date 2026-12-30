# Downloads tun2socks and Wintun from their official sites and verifies SHA-256.
# Only needed to rebuild: the release ZIP already contains both files.
$ErrorActionPreference = 'Stop'
$vendor = Join-Path $PSScriptRoot '..\Network\vendor'
$work = Join-Path $env:TEMP ("officelink-vendor-" + [guid]::NewGuid())
New-Item -ItemType Directory -Force $vendor, $work | Out-Null

function Get-Verified($Url, $Sha256, $Name) {
    $file = Join-Path $work $Name
    Invoke-WebRequest $Url -OutFile $file -UseBasicParsing
    if ((Get-FileHash $file -Algorithm SHA256).Hash -ne $Sha256) { throw "Checksum mismatch for $Url" }
    $folder = "$file.d"
    Expand-Archive $file $folder
    return $folder
}

$t = Get-Verified 'https://github.com/xjasonlyu/tun2socks/releases/download/v2.7.0/tun2socks-windows-amd64.zip' `
    'c5d46e9452f6c9cc7c15ab9158d6d6a0169ceecd6bca019ce476b49337d2be43' 'tun2socks.zip'
Copy-Item (Join-Path $t 'tun2socks-windows-amd64.exe') (Join-Path $vendor 'tun2socks.exe') -Force
Invoke-WebRequest 'https://raw.githubusercontent.com/xjasonlyu/tun2socks/v2.7.0/LICENSE' -OutFile (Join-Path $vendor 'LICENSE-tun2socks.txt') -UseBasicParsing

$w = Get-Verified 'https://www.wintun.net/builds/wintun-0.14.1.zip' `
    '07c256185d6ee3652e09fa55c0b673e2624b565e02c4b9091c79ca7d2f24ef51' 'wintun.zip'
Copy-Item (Join-Path $w 'wintun\bin\amd64\wintun.dll') $vendor -Force
Copy-Item (Join-Path $w 'wintun\LICENSE.txt') (Join-Path $vendor 'LICENSE-wintun.txt') -Force
Remove-Item $work -Recurse -Force
Write-Output "Vendor files are ready in $vendor"
