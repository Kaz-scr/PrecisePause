<# : batch portion
@echo off
setlocal
title Precise Pause Setup
set "PP_SELF=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -STA -Command "iex ([IO.File]::ReadAllText($env:PP_SELF))"
if errorlevel 1 (
  echo.
  echo Setup did not finish. Details are above.
  pause
)
goto :EOF
: end batch / begin PowerShell #>

# =========================================================================
#  Precise Pause - one-click installer (Windows 10 / 11, PowerShell 5.1)
#  Double-click -> choose a folder -> done.  Nothing else to install by hand.
# =========================================================================
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'          # makes downloads much faster in PS 5.1
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}
Add-Type -AssemblyName System.Windows.Forms
[Windows.Forms.Application]::EnableVisualStyles()

$AppName    = 'Precise Pause'
$PyVersions = @('3.12.10', '3.11.9')               # private Python if you don't have one
$Self       = $env:PP_SELF

function Say([string]$m, [string]$c = 'Gray') { Write-Host $m -ForegroundColor $c }
function Step([string]$m) { Write-Host ''; Write-Host ">> $m" -ForegroundColor Cyan }
function Popup([string]$m, [string]$icon = 'Information') {
    [Windows.Forms.MessageBox]::Show($m, "$AppName Setup", 'OK', $icon) | Out-Null
}
function Fail([string]$m) {
    Say $m 'Red'
    Popup $m 'Error'
    exit 1
}

Say ''
Say '  ======================================' 'Yellow'
Say '     Precise Pause  -  Setup' 'Yellow'
Say '     add-on for Revolution Macro' 'Yellow'
Say '  ======================================' 'Yellow'

# ---------------------------------------------------------------- 1. find Revolution
$docs    = [Environment]::GetFolderPath('MyDocuments')
$desktop = [Environment]::GetFolderPath('Desktop')
$rev = $null
try {
    $p = Get-Process -Name 'RevolutionMacro' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($p -and $p.Path) { $rev = $p.Path }
} catch {}
if (-not $rev) {
    foreach ($c in @("$docs\macro\RevolutionMacro.exe", 'C:\RevolutionMacro\RevolutionMacro.exe',
                     "$desktop\RevolutionMacro.exe", "$env:USERPROFILE\Downloads\RevolutionMacro.exe",
                     "$docs\RevolutionMacro\RevolutionMacro.exe")) {
        if (Test-Path -LiteralPath $c) { $rev = $c; break }
    }
}
if ($rev) { Say "Found Revolution: $rev" 'Green' } else { Say 'Revolution not found yet (you can pick it on first launch).' }

# ---------------------------------------------------------------- 2. choose folder
Step 'Choose where to install'
$start = $docs
if ($rev) { $start = Split-Path -Parent $rev }
$owner = New-Object Windows.Forms.Form
$owner.TopMost = $true
$owner.ShowInTaskbar = $false
$dlg = New-Object Windows.Forms.FolderBrowserDialog
$dlg.Description = "Choose where to install Precise Pause.`nYour Revolution Macro folder is a good choice. A 'PrecisePause' folder will be created inside it."
$dlg.ShowNewFolderButton = $true
$dlg.SelectedPath = $start
$res = $dlg.ShowDialog($owner)
$owner.Dispose()
if ($res -ne [Windows.Forms.DialogResult]::OK -or -not $dlg.SelectedPath) {
    Say 'Setup cancelled.' 'Yellow'
    exit 0
}
$chosen = $dlg.SelectedPath
if ((Split-Path -Leaf $chosen) -ieq 'PrecisePause') { $app = $chosen } else { $app = Join-Path $chosen 'PrecisePause' }
Say "Installing to: $app" 'Green'
New-Item -ItemType Directory -Force -Path $app | Out-Null

# ---------------------------------------------------------------- 3. unpack the app
Step 'Unpacking Precise Pause'
$txt = [IO.File]::ReadAllText($Self)
$m1 = '##PAYLOAD' + '-BEGIN##'
$m2 = '##PAYLOAD' + '-END##'
$i1 = $txt.LastIndexOf($m1)
$i2 = $txt.LastIndexOf($m2)
if ($i1 -lt 0 -or $i2 -le $i1) { Fail 'This setup file looks damaged. Please download it again.' }
$b64 = $txt.Substring($i1 + $m1.Length, $i2 - $i1 - $m1.Length) -replace '[^A-Za-z0-9+/=]', ''
$zip = Join-Path $env:TEMP ("PrecisePause_{0}.zip" -f ([guid]::NewGuid().ToString('N')))
[IO.File]::WriteAllBytes($zip, [Convert]::FromBase64String($b64))
# your settings / learned icon / python are kept: only the app files are replaced
Expand-Archive -LiteralPath $zip -DestinationPath $app -Force
Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
Get-ChildItem -LiteralPath $app -Recurse -File | Unblock-File -ErrorAction SilentlyContinue
Say 'Done.' 'Green'

# ---------------------------------------------------------------- 4. Python
Step 'Checking for Python'
$runtimeDir = Join-Path $app 'runtime'
$check = 'import sys,tkinter,venv,ensurepip;assert sys.version_info>=(3,9);print(sys.executable)'

function Test-Python([string]$exe, [string[]]$pre) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & $exe @pre -c $check 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) { return ([string]($out | Select-Object -Last 1)).Trim() }
    } catch {
    } finally { $ErrorActionPreference = $old }
    return $null
}

$py = $null
$candidates = @()
if (Test-Path -LiteralPath (Join-Path $runtimeDir 'python.exe')) {
    $candidates += , @((Join-Path $runtimeDir 'python.exe'), @())
}
if (Get-Command py -ErrorAction SilentlyContinue) { $candidates += , @('py', @('-3')) }
$onPath = Get-Command python -ErrorAction SilentlyContinue | Where-Object { $_.Source -notlike '*WindowsApps*' } | Select-Object -First 1
if ($onPath) { $candidates += , @($onPath.Source, @()) }
foreach ($c in $candidates) {
    $r = Test-Python $c[0] $c[1]
    if ($r) { $py = $r; break }
}

if ($py) {
    Say "Using Python: $py" 'Green'
} else {
    Say 'No suitable Python found - downloading a private copy (about 25 MB).'
    Say 'It is installed only inside the Precise Pause folder and does not change your system.'
    $setupDir = Join-Path $app 'runtime_setup'
    New-Item -ItemType Directory -Force -Path $setupDir | Out-Null
    $arch = ''
    if ([Environment]::Is64BitOperatingSystem) { $arch = '-amd64' }
    foreach ($v in $PyVersions) {
        $file = "python-$v$arch.exe"
        $inst = Join-Path $setupDir $file
        $url  = "https://www.python.org/ftp/python/$v/$file"
        try {
            if (-not (Test-Path -LiteralPath $inst)) {
                Say "Downloading $url"
                Invoke-WebRequest -Uri $url -OutFile $inst -UseBasicParsing
            }
            Say "Installing Python $v (quiet, just for Precise Pause)..."
            $instArgs = "/quiet InstallAllUsers=0 TargetDir=`"$runtimeDir`" Include_launcher=0 InstallLauncherAllUsers=0 " +
                    'Include_test=0 Include_doc=0 Include_dev=0 PrependPath=0 Shortcuts=0 AssociateFiles=0 ' +
                    'Include_tcltk=1 Include_pip=1 Include_venv=1'
            $proc = Start-Process -FilePath $inst -ArgumentList $instArgs -Wait -PassThru
            Say "Python installer finished (code $($proc.ExitCode))."
        } catch {
            Say "Could not get Python $v : $($_.Exception.Message)" 'Yellow'
            continue
        }
        $r = Test-Python (Join-Path $runtimeDir 'python.exe') @()
        if (-not $r) {
            # the same Python version may already be installed for this user somewhere else
            $mm = ($v.Split('.')[0..1] -join '.')
            try {
                $ip = (Get-ItemProperty "HKCU:\Software\Python\PythonCore\$mm\InstallPath" -ErrorAction Stop).'(default)'
                if ($ip) { $r = Test-Python (Join-Path $ip 'python.exe') @() }
            } catch {}
        }
        if ($r) { $py = $r; break }
    }
    if (-not $py) {
        Fail ("Couldn't download or install Python automatically.`n`nCheck your internet connection and run the setup again. " +
              'If it keeps failing, install Python from python.org and run the setup again.')
    }
    Say "Using Python: $py" 'Green'
}

# ---------------------------------------------------------------- 5. libraries
Step 'Installing what Precise Pause needs (first time: a minute or two)'
$venv  = Join-Path $app '.venv'
$vpy   = Join-Path $venv 'Scripts\python.exe'
$vpyw  = Join-Path $venv 'Scripts\pythonw.exe'
$req   = Join-Path $app 'requirements.txt'
$stamp = Join-Path $venv '.deps_ok'
$reqHash = (Get-FileHash -LiteralPath $req -Algorithm SHA256).Hash

$okVenv = $false
if (Test-Path -LiteralPath $vpy) { if (Test-Python $vpy @()) { $okVenv = $true } }
if (-not $okVenv) {
    if (Test-Path -LiteralPath $venv) { Remove-Item -LiteralPath $venv -Recurse -Force -ErrorAction SilentlyContinue }
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    & $py -m venv $venv
    $ErrorActionPreference = $old
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $vpy)) { Fail 'Could not create the Python environment for Precise Pause.' }
}
$have = ''
if (Test-Path -LiteralPath $stamp) { $have = (Get-Content -LiteralPath $stamp -Raw).Trim() }
if ($have -ne $reqHash) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    & $vpy -m pip install --disable-pip-version-check --no-warn-script-location -q --upgrade pip 2>&1 | Out-Null
    & $vpy -m pip install --disable-pip-version-check --no-warn-script-location -r $req
    $code = $LASTEXITCODE
    $ErrorActionPreference = $old
    if ($code -ne 0) { Fail 'Could not download the libraries Precise Pause needs. Check your internet connection and run the setup again.' }
    Set-Content -LiteralPath $stamp -Value $reqHash -Encoding ASCII
}
# quick self-test: can it load everything?
$old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
& $vpy -c 'import cv2, numpy, mss, pynput, tkinter' 2>&1 | Out-Null
$code = $LASTEXITCODE
$ErrorActionPreference = $old
if ($code -ne 0) { Fail 'The libraries installed but could not be loaded. Run the setup again; if it keeps happening, send the text in this window.' }
Say 'All set.' 'Green'

# ---------------------------------------------------------------- 6. settings + shortcuts
Step 'Creating shortcuts'
$settings = Join-Path $app 'precise_pause_settings.json'
$cfg = $null
if (Test-Path -LiteralPath $settings) {
    try { $cfg = Get-Content -LiteralPath $settings -Raw | ConvertFrom-Json } catch { $cfg = $null }
}
if (-not $cfg) { $cfg = New-Object PSObject }
if ($rev) { $cfg | Add-Member -NotePropertyName revolution_exe -NotePropertyValue $rev -Force }
$cfg | Add-Member -NotePropertyName shortcut_made -NotePropertyValue $true -Force
[IO.File]::WriteAllText($settings, ($cfg | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))

$shell = New-Object -ComObject WScript.Shell
$icon = "$vpyw,0"
if ($rev) { $icon = "$rev,0" }
function New-Link([string]$path, [string]$target, [string]$arguments, [string]$iconLoc, [string]$desc) {
    $s = $shell.CreateShortcut($path)
    $s.TargetPath = $target
    $s.Arguments = $arguments
    $s.WorkingDirectory = $app
    $s.IconLocation = $iconLoc
    $s.Description = $desc
    $s.Save()
}
$mainPy = Join-Path $app 'precise_pause.py'
$linkName = 'Revolution Macro + Precise Pause.lnk'
New-Link (Join-Path $desktop $linkName) $vpyw "`"$mainPy`" --with-revolution" $icon 'Opens Revolution Macro with the Precise Pause button'
$menu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Precise Pause'
New-Item -ItemType Directory -Force -Path $menu | Out-Null
New-Link (Join-Path $menu $linkName) $vpyw "`"$mainPy`" --with-revolution" $icon 'Opens Revolution Macro with the Precise Pause button'
New-Link (Join-Path $menu 'Uninstall Precise Pause.lnk') (Join-Path $app 'Uninstall Precise Pause.bat') '' "$env:SystemRoot\System32\shell32.dll,31" 'Remove Precise Pause'
Say 'Desktop and Start Menu shortcuts created.' 'Green'

# ---------------------------------------------------------------- 7. done
Step 'Finished'
Say "Installed to: $app" 'Green'
Popup ("Precise Pause is installed.`n`n" +
       "To play: double-click 'Revolution Macro + Precise Pause' on your Desktop.`n" +
       "It opens Revolution with a target button on its window - click it to turn Precise Pause ON/OFF (or press F7).`n`n" +
       "Installed in:`n$app")
exit 0

<#
##PAYLOAD-BEGIN##
__PAYLOAD__
##PAYLOAD-END##
#>
