; z-note 安装包脚本，编译前先生成包含内置字体的 dist\z-note.exe：
;   powershell -ExecutionPolicy Bypass -File scripts\package.ps1 -Installer
; AppVersion 由打包脚本从 version.py 读取并传入，禁止手工维护第二份版本号。
#ifndef AppVersion
  #error "Build with scripts/package.ps1 -Installer"
#endif

; TestBuild 只用于在开发机上测试安装和升级：换用独立的标识、互斥量、目录和快捷方式，不碰已安装的正式版。
#ifdef TestBuild
  #define AppIdValue "{{5E0D7C1B-9B0E-4C51-A7F0-2B6E3D5A9C41}"
  #define MutexName "z-note-test-installer-mutex"
  #define DirName "z-note-test"
  #define RunValue "z-note-test"
  #define OutputSuffix "-test"
#else
  #define AppIdValue "{{A7DD33A3-341C-4C50-8E9D-6CFC1FB330FC}"
  #define MutexName "z-note-singleton-mutex"
  #define DirName "z-note"
  #define RunValue "z-note"
  #define OutputSuffix ""
#endif

[Setup]
AppId={#AppIdValue}
AppName=z-note
AppVersion={#AppVersion}
AppMutex={#MutexName}
UninstallDisplayName=z-note 便签
DefaultDirName={localappdata}\Programs\{#DirName}
AppendDefaultDirName=no
PrivilegesRequired=lowest
UsePreviousAppDir=yes
AlwaysShowDirOnReadyPage=yes
CloseApplications=no
RestartApplications=no
DisableProgramGroupPage=yes
WizardSizePercent=110,100
OutputDir=..\dist
OutputBaseFilename=z-note-setup-{#AppVersion}{#OutputSuffix}
SetupIconFile=..\assets\icons\app.ico
UninstallDisplayIcon={app}\z-note.exe

[Languages]
Name: "chinesesimplified"; MessagesFile: "Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\z-note.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#DirName}"; Filename: "{app}\z-note.exe"
Name: "{autodesktop}\{#DirName}"; Filename: "{app}\z-note.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\z-note.exe"; Description: "{cm:LaunchProgram,z-note}"; Flags: nowait postinstall skipifsilent runascurrentuser; BeforeInstall: PrepareAppLaunch
Filename: "{app}\z-note.exe"; Flags: nowait skipifnotsilent runascurrentuser; Check: IsAppUpdate; BeforeInstall: PrepareAppLaunch

[Code]
function IsAppUpdate: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:ZNOTEUPDATE|0}') = '1');
end;

function InitializeSetup: Boolean;
var
  Attempt: Integer;
begin
  if IsAppUpdate then
  begin
    // The old app saves its data before starting Setup, then releases AppMutex on exit.
    for Attempt := 1 to 150 do
    begin
      if not CheckForMutexes('{#MutexName}') then
        Break;
      Sleep(100);
    end;
  end;
  Result := True;
end;

procedure InitializeWizard;
begin
  // Leave room for themed checkboxes when the monitors use different scaling.
  WizardForm.TasksList.Offset := WizardForm.TasksList.Offset + ScaleX(8);
  WizardForm.RunList.Offset := WizardForm.RunList.Offset + ScaleX(8);
  WizardForm.ReadyMemo.WordWrap := True;
  WizardForm.ReadyMemo.ScrollBars := ssVertical;
end;

function SetEnvironmentVariable(lpName, lpValue: String): BOOL;
  external 'SetEnvironmentVariableW@kernel32.dll stdcall';

procedure PrepareAppLaunch;
begin
  // Older clients pass their PyInstaller environment through Setup as well.
  // Force a fresh extraction after the old process has removed its _MEI folder.
  if not SetEnvironmentVariable('PYINSTALLER_RESET_ENVIRONMENT', '1') then
    RaiseException('Unable to reset the application launch environment.');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  // 卸载时清掉开机自启项，避免残留指向已删除 exe 的注册表值
  if CurUninstallStep = usUninstall then
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#RunValue}');
end;
