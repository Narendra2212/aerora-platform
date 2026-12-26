; Per-user install, so no administrator rights are needed.
[Setup]
AppId={{6B0C2F5E-3C0B-4B57-9B0E-7F1D0C9A4E21}
AppName=Aerora
AppVersion=0.3.0
AppPublisher=Aerora Dynamics
DefaultDirName={localappdata}\Programs\Aerora
DefaultGroupName=Aerora
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Aerora-Setup
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Files]
Source: "..\dist\Aerora\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Aerora"; Filename: "{app}\Aerora.exe"
Name: "{autodesktop}\Aerora"; Filename: "{app}\Aerora.exe"; Tasks: desktopicon

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"

[Run]
Filename: "{app}\Aerora.exe"; Description: "Open Aerora"; Flags: nowait postinstall skipifsilent
