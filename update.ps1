# Downloads the latest files from GitHub over this folder.
# Keys (.env), settings, holdings and alert history are not in the download, so they stay.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$port = if ($env:PORT) { [int]$env:PORT } else { 5000 }
$url = 'https://github.com/jjongki21/stockwatch/archive/refs/heads/main.zip'
if (Test-Path "$root\.git") { Write-Host 'This folder is managed by Git. Use git pull instead.'; exit 1 }
$tmp = Join-Path $env:TEMP ('sw_update_' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $tmp | Out-Null
try {
    Write-Host 'Downloading...'
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = 'SilentlyContinue'
    Invoke-WebRequest $url -OutFile "$tmp\code.zip" -UseBasicParsing -TimeoutSec 60
    Expand-Archive "$tmp\code.zip" "$tmp\x"
    $src = (Get-ChildItem "$tmp\x" -Directory | Select-Object -First 1).FullName
    if (-not (Test-Path "$src\app.py") -or -not (Test-Path "$src\static\index.html") -or -not (Test-Path "$src\run.cmd")) { throw 'The download is incomplete.' }

    # Stop only a StockWatch server on this port
    Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | ForEach-Object {
        $p = Get-CimInstance Win32_Process -Filter "ProcessId=$($_.OwningProcess)"
        if ($p.CommandLine -like '*app.py*') { Stop-Process -Id $p.ProcessId -Force; Start-Sleep 2 }
    }

    Copy-Item "$src\*" $root -Recurse -Force
    Write-Host 'Updated.'
}
catch {
    Write-Host "Update failed: $($_.Exception.Message)"
    exit 1
}
finally {
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
