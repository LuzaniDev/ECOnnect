; ECOnnect v2.2.0 - Setup Installer
; Inno Setup Script

#define MyAppName "ECOnnect"
#define MyAppVersion "2.2.0"
#define MyAppPublisher "ECOnnect"
#define MyAppURL "http://localhost:9899"
#define MyAppExeName "ECOnnect.exe"
#define MyInicializadorName "ECOnnectInicializador.exe"
#define MyConfiguradorName "ECOnnectConfigurador.exe"
#define MyWatcherName "ECOnnectWatcher.exe"
#define MyNssmName "nssm.exe"
#define MyServiceName "ECOnnectWatcher"

[Setup]
AppId={{A1B2C3D4-E5F6-7890-ABCD-EF1234567890}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=installer_output
OutputBaseFilename=ECOnnect_v{#MyAppVersion}_Setup
SetupIconFile=frontend\assets\app_icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64

[Languages]
Name: "portuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na &Área de Trabalho"; GroupDescription: "Atalhos:"; Flags: checkedonce

[Files]
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\{#MyInicializadorName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\{#MyConfiguradorName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\{#MyWatcherName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "tools\{#MyNssmName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "frontend\assets\*"; DestDir: "{app}\frontend\assets"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "backend\.env.example"; DestDir: "{app}"; DestName: ".env"; Flags: ignoreversion onlyifdoesntexist
Source: "PATCHNOTES_v2.2.0.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{group}\Inicializador"; Filename: "{app}\{#MyInicializadorName}"; WorkingDir: "{app}"
Name: "{group}\Configurador"; Filename: "{app}\{#MyConfiguradorName}"; WorkingDir: "{app}"
Name: "{group}\Desinstalar {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{commondesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Iniciar {#MyAppName}"; Flags: nowait postinstall skipifsilent shellexec
Filename: "{sys}\schtasks.exe"; Parameters: "/Create /SC ONLOGON /TN ""ECOnnect"" /TR ""{app}\{#MyAppExeName}"" /RL HIGHEST /F"; Flags: runhidden skipifdoesntexist; Description: "Agendar inicializacao automatica"
Filename: "{app}\{#MyNssmName}"; Parameters: "install {#MyServiceName} ""{app}\{#MyWatcherName}"""; Flags: runhidden; StatusMsg: "Instalando servico vigia de boletos..."
Filename: "{app}\{#MyNssmName}"; Parameters: "set {#MyServiceName} AppDirectory ""{app}"""; Flags: runhidden
Filename: "{app}\{#MyNssmName}"; Parameters: "set {#MyServiceName} AppStdout ""{app}\watcher.log"""; Flags: runhidden
Filename: "{app}\{#MyNssmName}"; Parameters: "set {#MyServiceName} AppStderr ""{app}\watcher.err.log"""; Flags: runhidden
Filename: "{app}\{#MyNssmName}"; Parameters: "set {#MyServiceName} AppRotateFiles 1"; Flags: runhidden
Filename: "{app}\{#MyNssmName}"; Parameters: "set {#MyServiceName} AppRotateBytes 1048576"; Flags: runhidden
Filename: "{app}\{#MyNssmName}"; Parameters: "set {#MyServiceName} AppExit Default Restart"; Flags: runhidden
Filename: "{app}\{#MyNssmName}"; Parameters: "set {#MyServiceName} AppThrottle 30000"; Flags: runhidden
Filename: "{app}\{#MyNssmName}"; Parameters: "set {#MyServiceName} Start SERVICE_AUTO_START"; Flags: runhidden
Filename: "{app}\{#MyNssmName}"; Parameters: "start {#MyServiceName}"; Flags: runhidden; StatusMsg: "Iniciando servico vigia de boletos..."

[UninstallRun]
Filename: "{app}\{#MyNssmName}"; Parameters: "stop {#MyServiceName}"; Flags: runhidden skipifdoesntexist
Filename: "{app}\{#MyNssmName}"; Parameters: "remove {#MyServiceName} confirm"; Flags: runhidden skipifdoesntexist
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN ""ECOnnect"" /F"; Flags: runhidden skipifdoesntexist

[Code]
function InitializeSetup: Boolean;
begin
  Result := True;
end;
