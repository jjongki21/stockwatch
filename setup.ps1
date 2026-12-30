# First run only: puts a private copy of Python and the required packages into .\python
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$ver = '3.12.10'
$dir = Join-Path $root 'python'
$new = Join-Path $root 'python.new'
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = 'SilentlyContinue'
    Remove-Item $new -Recurse -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory $new | Out-Null
    Write-Host 'First-time setup. This needs the internet and takes a few minutes.'
    Write-Host '1/3 Downloading Python...'
    Invoke-WebRequest "https://www.python.org/ftp/python/$ver/python-$ver-embed-amd64.zip" -OutFile "$new\py.zip" -UseBasicParsing -TimeoutSec 120
    Expand-Archive "$new\py.zip" $new -Force
    Remove-Item "$new\py.zip"
    # Enable installed packages, and let Python import the app files one folder up
    $pth = (Get-ChildItem $new -Filter 'python*._pth').FullName
    $lines = (Get-Content $pth) -replace '^#\s*import site', 'import site'
    Set-Content $pth -Value ($lines + '..') -Encoding ascii
    Write-Host '2/3 Downloading the package installer...'
    Invoke-WebRequest 'https://bootstrap.pypa.io/get-pip.py' -OutFile "$new\get-pip.py" -UseBasicParsing -TimeoutSec 120
    & "$new\python.exe" "$new\get-pip.py" --no-warn-script-location --quiet
    if ($LASTEXITCODE -ne 0) { throw 'pip could not be installed.' }
    Write-Host '3/3 Installing packages...'
    & "$new\python.exe" -m pip install -r "$root\requirements.txt" --no-warn-script-location --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Packages could not be installed.' }
    Remove-Item $dir -Recurse -Force -ErrorAction SilentlyContinue
    Rename-Item $new 'python'
    Write-Host 'Setup finished.'
}
catch {
    Write-Host "Setup failed: $($_.Exception.Message)"
    Remove-Item $new -Recurse -Force -ErrorAction SilentlyContinue
    exit 1
}
