<# : batch portion
@echo off
setlocal
title Uninstall Precise Pause
set "PP_SELF=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -STA -Command "iex ([IO.File]::ReadAllText($env:PP_SELF))"
goto :EOF
: end batch / begin PowerShell #>

# Removes Precise Pause: its folder, shortcuts and (if setup installed one) its private Python.
# Revolution Macro itself is not touched.
$ErrorActionPreference = 'Continue'
Add-Type -AssemblyName System.Windows.Forms
$app = Split-Path -Parent $env:PP_SELF
$q = [Windows.Forms.MessageBox]::Show("Remove Precise Pause from:`n$app`n`nRevolution Macro is not touched.",
        'Uninstall Precise Pause', 'YesNo', 'Question')
if ($q -ne 'Yes') { exit 0 }

# close Precise Pause if it is running from this folder
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*$app*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Milliseconds 500

# private Python (only if setup installed it into this folder)
$setupDir = Join-Path $app 'runtime_setup'
if (Test-Path -LiteralPath $setupDir) {
    Get-ChildItem -LiteralPath $setupDir -Filter 'python-*.exe' | ForEach-Object {
        Write-Host "Removing private Python ($($_.Name))..."
        Start-Process -FilePath $_.FullName -ArgumentList '/uninstall /quiet' -Wait
    }
}

# shortcuts
$linkName = 'Revolution Macro + Precise Pause.lnk'
Remove-Item -LiteralPath (Join-Path ([Environment]::GetFolderPath('Desktop')) $linkName) -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath (Join-Path ([Environment]::GetFolderPath('Programs')) 'Precise Pause') -Recurse -Force -ErrorAction SilentlyContinue

[Windows.Forms.MessageBox]::Show('Precise Pause has been removed.', 'Uninstall Precise Pause', 'OK', 'Information') | Out-Null
# the folder itself: deleted a moment after this window closes (it can't delete itself while open)
$cmd = "/c timeout /t 2 /nobreak >nul & rd /s /q `"$app`""
Start-Process -FilePath "$env:ComSpec" -ArgumentList $cmd -WindowStyle Hidden -WorkingDirectory $env:TEMP
