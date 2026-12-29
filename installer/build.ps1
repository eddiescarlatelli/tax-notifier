#builds installer\output\Instalador-Notificador-IPVA.exe on the developer's windows machine
#usage, inside the installer folder:  powershell -ExecutionPolicy Bypass -File build.ps1
#to use other versions:                powershell -ExecutionPolicy Bypass -File build.ps1 -NodeVersion 18.20.4
param(
    [string]$PythonVersion = "3.12.10",
    [string]$NodeVersion = "20.18.1"
)

$ErrorActionPreference = "Stop"
#old windows powershell versions dont use tls 1.2 by default and the downloads fail
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = "SilentlyContinue"

$here = $PSScriptRoot
$deps = Join-Path $here "deps"
New-Item -ItemType Directory -Force -Path $deps | Out-Null

#---------- checks the myzap folder ----------
$myzap = Join-Path $here "myzap"
if (-not (Test-Path (Join-Path $myzap "package.json"))) {
    throw "Copy your working MyZap folder (with its .env) to $myzap before building."
}
if (-not (Test-Path (Join-Path $myzap ".env"))) {
    Write-Warning "installer\myzap has no .env file: the server will not start on the client's computer without it."
}

#---------- downloads python and node.js (only once) ----------
$files = @{
    "python-$PythonVersion-amd64.exe" = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-amd64.exe"
    "node-v$NodeVersion-win-x64.zip"  = "https://nodejs.org/dist/v$NodeVersion/node-v$NodeVersion-win-x64.zip"
}
foreach ($name in $files.Keys) {
    $dest = Join-Path $deps $name
    if (-not (Test-Path $dest)) {
        Write-Host "Downloading $name..."
        Invoke-WebRequest -Uri $files[$name] -OutFile $dest -UseBasicParsing
    }
}

#---------- compiles with inno setup ----------
$iscc = @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    throw "Inno Setup 6 not found. Install it from https://jrsoftware.org/isdl.php and run again."
}

& $iscc "/DPythonVersion=$PythonVersion" "/DNodeVersion=$NodeVersion" (Join-Path $here "setup.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Write-Host "Done: $(Join-Path $here 'output\Instalador-Notificador-IPVA.exe')"
