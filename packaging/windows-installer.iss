#ifndef AppVersion
  #define AppVersion "0.4.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\HardwareAgentForge"
#endif
#ifndef OutputDir
  #define OutputDir "..\release"
#endif
[Setup]
AppId={{49D78BC4-DAAA-414A-B785-C040E2165908}
AppName=Hardware Agent Forge
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\Hardware Agent Forge
DefaultGroupName=Hardware Agent Forge
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=HardwareAgentForge-{#AppVersion}-windows-x64-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\HardwareAgentForge.exe
[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{autoprograms}\Hardware Agent Forge"; Filename: "{app}\HardwareAgentForge.exe"
Name: "{autodesktop}\Hardware Agent Forge"; Filename: "{app}\HardwareAgentForge.exe"; Tasks: desktopicon
[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
[Run]
Filename: "{app}\HardwareAgentForge.exe"; Description: "Launch Hardware Agent Forge"; Flags: nowait postinstall skipifsilent
