; Inno Setup script for Pixle Backup
#define MyAppName "Pixle Backup"
#define MyAppVersion "1.0.0-dev"
#define MyAppExeName "PixleBackup.exe"

[Setup]
AppId={{D4E5B6C9-1C24-4E2A-9B88-4ED0C0F9E3DE}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=Pixle
DefaultDirName={commonpf}\Pixle Backup
DefaultGroupName=Pixle Backup
OutputDir=output
OutputBaseFilename=PixleBackupSetup
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
DisableDirPage=no
DisableProgramGroupPage=no
Compression=lzma
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop icon"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
Source: "..\dist\PixleBackup.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\config\*"; DestDir: "{app}\config"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\platform-tools\*"; DestDir: "{app}\platform-tools"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\QUICKSTART.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Pixle Backup\Pixle Backup"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\Pixle Backup"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch Pixle Backup"; Flags: nowait postinstall skipifsilent
