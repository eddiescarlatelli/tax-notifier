; Inno Setup script for the Notificador de IPVA installer.
; Don't compile this file directly: run build.ps1, which downloads Python and Node.js first.

#define AppName "Notificador de IPVA"
#define AppVersion "1.0"
#ifndef PythonVersion
  #define PythonVersion "3.12.10"
#endif
#ifndef NodeVersion
  #define NodeVersion "22.24.0"
#endif
#define PythonInstaller "python-" + PythonVersion + "-amd64.exe"
#define NodeZip "node-v" + NodeVersion + "-win-x64.zip"

[Setup]
AppId={{6E3C1D7A-4B52-4F7E-9A0C-2D8F5B1E9C43}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppName}
; installed in the user's own folder: no administrator needed, and the program can save
; the spreadsheet, the dates and the logs next to itself
DefaultDirName={localappdata}\NotificadorIPVA
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
DisableDirPage=yes
OutputDir=output
OutputBaseFilename=Instalador-Notificador-IPVA
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName={#AppName}
#if FileExists(AddBackslash(SourcePath) + "..\icone.ico")
SetupIconFile=..\icone.ico
#endif

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Files]
Source: "..\interface.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\tax-notifier.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\data-treatment.py"; DestDir: "{app}"; Flags: ignoreversion
#if FileExists(AddBackslash(SourcePath) + "..\icone.ico")
Source: "..\icone.ico"; DestDir: "{app}"; Flags: ignoreversion
#endif
; MyZap, downloaded by build.ps1 (or a copy put in installer\myzap before building).
; node_modules is rebuilt by npm install on the user's computer; instances, tokens and database hold WhatsApp sessions
; of the computer where it was built, so they must not go to the client (the database is created by post-install.ps1)
Source: "myzap\*"; DestDir: "{app}\myzap"; Excludes: "node_modules,.git,tokens,instances,database"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "post-install.ps1"; DestDir: "{app}\setup"; Flags: ignoreversion
; the Python installer is kept so the uninstaller can remove Python too
Source: "deps\{#PythonInstaller}"; DestDir: "{app}\setup"; Flags: ignoreversion
Source: "deps\{#NodeZip}"; DestDir: "{tmp}"

[UninstallRun]
Filename: "{app}\setup\{#PythonInstaller}"; Parameters: "/quiet /uninstall"; Check: PythonInstalledBySetup; RunOnceId: "RemovePython"; Flags: waituntilterminated

[UninstallDelete]
; removes everything created after the install too (node, node_modules, python libraries, logs, saved dates)
Type: filesandordirs; Name: "{app}"
Type: files; Name: "{userdesktop}\{#AppName}.lnk"
Type: files; Name: "{userprograms}\{#AppName}.lnk"

[Code]
function PythonInstalledBySetup: Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\setup\python-installed.txt'));
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  Params: String;
begin
  if CurStep = ssPostInstall then
  begin
    WizardForm.StatusLabel.Caption := 'Instalando Python, Node.js e MyZap. Isso pode levar alguns minutos...';
    WizardForm.FilenameLabel.Caption := '';
    WizardForm.ProgressGauge.Style := npbstMarquee;
    Params := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\setup\post-install.ps1') + '"' +
              ' -AppDir "' + ExpandConstant('{app}') + '"' +
              ' -PythonInstaller "' + ExpandConstant('{app}\setup\{#PythonInstaller}') + '"' +
              ' -NodeZip "' + ExpandConstant('{tmp}\{#NodeZip}') + '"';
    if not Exec('powershell.exe', Params, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then
      MsgBox('A instalação não foi concluída. Verifique a conexão com a internet e rode o instalador de novo.' + #13#10#13#10 +
             'Detalhes em: ' + ExpandConstant('{app}\setup\install.log'), mbError, MB_OK);
    WizardForm.ProgressGauge.Style := npbstNormal;
  end;
end;
