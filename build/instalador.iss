#ifndef AppVer
  #define AppVer "1.0.0"
#endif

[Setup]
AppId={{7B0C6E2A-5A51-4C3B-9F1E-5B0A1D2C3E4F}
AppName=SpotiBaixa
AppVersion={#AppVer}
AppPublisher=Otavio Freitas
DefaultDirName={localappdata}\Programs\SpotiBaixa
DefaultGroupName=SpotiBaixa
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\saida
OutputBaseFilename=SpotiBaixa-Setup
SetupIconFile=icone.ico
UninstallDisplayIcon={app}\SpotiBaixa.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "pt"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "atalho"; Description: "Criar atalho na Área de Trabalho"; Flags: checkedonce

[Files]
Source: "..\dist\SpotiBaixa\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\SpotiBaixa"; Filename: "{app}\SpotiBaixa.exe"
Name: "{userdesktop}\SpotiBaixa"; Filename: "{app}\SpotiBaixa.exe"; Tasks: atalho

[Run]
Filename: "{app}\SpotiBaixa.exe"; Description: "Abrir o SpotiBaixa"; Flags: nowait postinstall skipifsilent
