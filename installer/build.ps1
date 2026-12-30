#builds installer\output\Instalador-Notificador-IPVA.exe on the developer's windows machine
#usage, inside the installer folder:  powershell -ExecutionPolicy Bypass -File build.ps1
#node 22.12 or newer is required: wppconnect uses puppeteer 25+, which only loads on it
#to use other versions:                powershell -ExecutionPolicy Bypass -File build.ps1 -NodeVersion 22.24.0
param(
    [string]$PythonVersion = "3.12.10",
    [string]$NodeVersion = "22.24.0"
)

$ErrorActionPreference = "Stop"
#old windows powershell versions dont use tls 1.2 by default and the downloads fail
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = "SilentlyContinue"

$here = $PSScriptRoot
$deps = Join-Path $here "deps"
New-Item -ItemType Directory -Force -Path $deps | Out-Null

#---------- myzap ----------
#if there is no myzap in installer\myzap, it downloads the myzap2.0 branch from github (billbarsch/myzap)
#to use another copy of myzap, put it in installer\myzap before running this script
$myzap = Join-Path $here "myzap"
if (-not (Test-Path (Join-Path $myzap "package.json"))) {
    $zip = Join-Path $deps "myzap-myzap2.0.zip"
    if (-not (Test-Path $zip)) {
        Write-Host "Downloading MyZap..."
        Invoke-WebRequest -Uri "https://github.com/billbarsch/myzap/archive/refs/heads/myzap2.0.zip" -OutFile $zip -UseBasicParsing
    }
    $temp = Join-Path $deps "myzap-temp"
    if (Test-Path $temp) { Remove-Item -Recurse -Force $temp }
    if (Test-Path $myzap) { Remove-Item -Recurse -Force $myzap }
    Expand-Archive -Path $zip -DestinationPath $temp
    #the zip has the folder myzap-myzap2.0 inside
    Move-Item -Path (Join-Path $temp "myzap-myzap2.0") -Destination $myzap
    Remove-Item -Recurse -Force $temp
}

#creates the .env from the example that comes with myzap: port 3333, TOKEN=123456 and the wppconnect engine
$envFile = Join-Path $myzap ".env"
if (-not (Test-Path $envFile)) {
    $text = Get-Content -Raw (Join-Path $myzap ".env_exemplo")
    $text = $text -replace "(?m)^ENGINE=.*$", "ENGINE=2"
    #written without BOM, the dotenv library doesnt expect it
    [IO.File]::WriteAllText($envFile, $text, (New-Object Text.UTF8Encoding $false))
    Write-Host "Created installer\myzap\.env (TOKEN=123456)"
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
