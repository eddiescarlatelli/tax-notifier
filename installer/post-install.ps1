#runs at the end of the setup, on the end user's computer, to install python, node.js, the myzap dependencies and create the desktop shortcut
#everything is installed inside the program folder, so it doesnt need administrator rights and doesnt mess with other programs
#(this file has no accents on purpose: windows powershell 5 reads files without BOM as ANSI and would break them)
param(
    [Parameter(Mandatory = $true)][string]$AppDir,
    [Parameter(Mandatory = $true)][string]$PythonInstaller,
    [Parameter(Mandatory = $true)][string]$NodeZip
)

$ErrorActionPreference = "Stop"
$SetupDir = Join-Path $AppDir "setup"
$Log = Join-Path $SetupDir "install.log"
$PythonDir = Join-Path $AppDir "python"
$NodeDir = Join-Path $AppDir "node"
$MyZapDir = Join-Path $AppDir "myzap"

function Write-Log($text) {
    $line = "[{0}] {1}" -f (Get-Date -Format "dd/MM/yyyy HH:mm:ss"), $text
    Add-Content -Path $Log -Value $line
}

#runs a program, saves everything it prints in the log and stops the setup if it fails
function Invoke-Step($title, $file, $arguments, $workDir) {
    Write-Log "== $title"
    $out = Join-Path $SetupDir "step-out.txt"
    $err = Join-Path $SetupDir "step-err.txt"
    $p = Start-Process -FilePath $file -ArgumentList $arguments -WorkingDirectory $workDir `
        -Wait -PassThru -NoNewWindow -RedirectStandardOutput $out -RedirectStandardError $err
    Get-Content $out, $err -ErrorAction SilentlyContinue | Add-Content -Path $Log
    Remove-Item $out, $err -ErrorAction SilentlyContinue
    if ($p.ExitCode -ne 0) {
        throw "$title falhou (codigo $($p.ExitCode))"
    }
}

try {
    New-Item -ItemType Directory -Force -Path $SetupDir | Out-Null
    Write-Log "Inicio da instalacao em $AppDir"

    #---------- python ----------
    #per user install inside the program folder, with tkinter (tcltk) and pip, without touching the PATH
    $pyArgs = "/quiet InstallAllUsers=0 TargetDir=`"$PythonDir`" Include_launcher=0 InstallLauncherAllUsers=0 " +
              "Include_tcltk=1 Include_pip=1 Include_test=0 Include_doc=0 PrependPath=0 Shortcuts=0 AssociateFiles=0 " +
              "/log `"$(Join-Path $SetupDir 'python-install.log')`""
    Invoke-Step "Instalando Python" $PythonInstaller $pyArgs $SetupDir

    $python = Join-Path $PythonDir "python.exe"
    if (Test-Path $python) {
        #marks that python was installed by this setup, so the uninstaller removes it too
        Set-Content -Path (Join-Path $SetupDir "python-installed.txt") -Value "1"
    }
    else {
        #if the same python version was already installed for this user, the python installer keeps the old folder,
        #so it looks for it in the registry
        foreach ($root in "HKCU:", "HKLM:") {
            $reg = Get-ItemProperty "$root\Software\Python\PythonCore\3.12\InstallPath" -ErrorAction SilentlyContinue
            if ($reg -and (Test-Path (Join-Path $reg.'(default)' "python.exe"))) {
                $python = Join-Path $reg.'(default)' "python.exe"
                break
            }
        }
    }
    if (-not (Test-Path $python)) { throw "Python nao foi encontrado depois da instalacao" }
    Write-Log "Python: $python"
    $pythonw = Join-Path (Split-Path $python) "pythonw.exe"

    #---------- python libraries ----------
    Invoke-Step "Instalando bibliotecas do Python" $python `
        "-m pip install --upgrade --no-warn-script-location pandas requests pytz" $SetupDir

    #---------- node.js ----------
    #uses the zip version of node.js, it only needs to be extracted, no installer and no administrator
    if (Test-Path $NodeDir) { Remove-Item -Recurse -Force $NodeDir }
    New-Item -ItemType Directory -Force -Path $NodeDir | Out-Null
    Write-Log "== Extraindo Node.js"
    #tar comes with windows 10 and is much faster than Expand-Archive, the zip has a folder inside, so it is skipped
    $tar = Join-Path $env:SystemRoot "System32\tar.exe"
    $extracted = $false
    if (Test-Path $tar) {
        $p = Start-Process -FilePath $tar -ArgumentList "-xf `"$NodeZip`" -C `"$NodeDir`" --strip-components=1" `
            -Wait -PassThru -NoNewWindow
        $extracted = ($p.ExitCode -eq 0) -and (Test-Path (Join-Path $NodeDir "npm.cmd"))
    }
    if (-not $extracted) {
        $temp = Join-Path $SetupDir "node-temp"
        Expand-Archive -Path $NodeZip -DestinationPath $temp -Force
        $inner = Get-ChildItem $temp -Directory | Select-Object -First 1
        Get-ChildItem $inner.FullName | Move-Item -Destination $NodeDir -Force
        Remove-Item -Recurse -Force $temp
    }
    $npm = Join-Path $NodeDir "npm.cmd"
    if (-not (Test-Path $npm)) { throw "Node.js nao foi extraido" }

    #---------- myzap ----------
    #npm needs to find node.exe, which is in the same folder
    $env:PATH = "$NodeDir;$env:PATH"
    Invoke-Step "Instalando dependencias do MyZap (npm install)" $npm "install --no-audit --no-fund" $MyZapDir

    #myzap 2.0 keeps the sessions in a sqlite database that has to be created before the first npm start
    #(the same as its scripts/database.sh, which only runs on linux); both steps can be repeated without problems
    New-Item -ItemType Directory -Force -Path (Join-Path $MyZapDir "database") | Out-Null
    $npx = Join-Path $NodeDir "npx.cmd"
    Invoke-Step "Criando o banco de dados do MyZap" $npx "--yes sequelize-cli@6 db:migrate" $MyZapDir
    Invoke-Step "Criando o usuario inicial do MyZap" $npx "--yes sequelize-cli@6 db:seed:all" $MyZapDir

    #---------- shortcuts ----------
    #pythonw opens the interface without the black terminal window
    $shell = New-Object -ComObject WScript.Shell
    $targets = @(
        (Join-Path ([Environment]::GetFolderPath("Desktop")) "Notificador de IPVA.lnk"),
        (Join-Path ([Environment]::GetFolderPath("Programs")) "Notificador de IPVA.lnk")
    )
    foreach ($path in $targets) {
        $link = $shell.CreateShortcut($path)
        $link.TargetPath = $pythonw
        $link.Arguments = "`"$(Join-Path $AppDir 'interface.py')`""
        $link.WorkingDirectory = $AppDir
        $link.Description = "Notificador de IPVA"
        $icon = Join-Path $AppDir "icone.ico"
        if (Test-Path $icon) { $link.IconLocation = $icon }
        $link.Save()
    }

    Write-Log "Instalacao concluida"
    exit 0
}
catch {
    Write-Log "ERRO: $($_.Exception.Message)"
    exit 1
}
