# Downloads the latest code from GitHub and replaces the app files only.
# Keys (.env), settings, holdings and alert history are left untouched.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$port = if ($env:PORT) { [int]$env:PORT } else { 5000 }
$url = 'https://github.com/jjongki21/stockwatch/archive/refs/heads/main.zip'
$tmp = Join-Path $env:TEMP ('sw_update_' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $tmp | Out-Null
try {
    Write-Host 'Downloading...'
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = 'SilentlyContinue'
    Invoke-WebRequest $url -OutFile "$tmp\code.zip" -UseBasicParsing -TimeoutSec 60
    Expand-Archive "$tmp\code.zip" "$tmp\x"
    $src = (Get-ChildItem "$tmp\x" -Directory | Select-Object -First 1).FullName
    if (-not (Test-Path "$src\app.py") -or -not (Test-Path "$src\static\index.html")) { throw 'The download is incomplete.' }

    # Check the new code before touching the current one
    & "$root\python\python.exe" -E -s -X utf8 -c "import ast,pathlib,sys;[ast.parse(p.read_text(encoding='utf-8')) for p in pathlib.Path(sys.argv[1]).glob('*.py')]" $src
    if ($LASTEXITCODE -ne 0) { throw 'The new code has an error.' }

    # Stop only the server that runs from this folder
    Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | ForEach-Object {
        $p = Get-Process -Id $_.OwningProcess
        if ($p.Path -eq "$root\python\python.exe") { Stop-Process -Id $p.Id -Force; $p.WaitForExit(10000) | Out-Null }
    }

    New-Item -ItemType Directory "$root\previous\static" -Force | Out-Null
    Copy-Item "$root\*.py" "$root\previous" -Force
    Copy-Item "$root\static\*" "$root\previous\static" -Recurse -Force
    Copy-Item "$src\*.py" $root -Force
    Copy-Item "$src\static\*" "$root\static" -Recurse -Force
    Write-Host 'Updated.'
}
catch {
    Write-Host "Update failed: $($_.Exception.Message)"
    exit 1
}
finally {
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
