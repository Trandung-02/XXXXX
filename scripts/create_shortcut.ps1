# Tao shortcut trong folder project (khong hien CMD)
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path (Join-Path $root "main.py"))) {
    $root = $PSScriptRoot
    if (-not (Test-Path (Join-Path $root "main.py"))) {
        $root = Split-Path -Parent $MyInvocation.MyCommand.Path
        $root = Split-Path -Parent $root
    }
}

# Script nam trong scripts/ → root = parent
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $scriptDir

$vbs = Join-Path $root "launch.vbs"
$ico = Join-Path $root "assets\app_icon.ico"
$shortcutPath = Join-Path $root "Auto Login Facebook.lnk"

if (-not (Test-Path $vbs)) { throw "Khong tim thay launch.vbs" }
if (-not (Test-Path $ico)) { throw "Khong tim thay app_icon.ico" }

$wsh = New-Object -ComObject WScript.Shell
$sc = $wsh.CreateShortcut($shortcutPath)
$sc.TargetPath = "wscript.exe"
$sc.Arguments = "`"$vbs`""
$sc.WorkingDirectory = $root
$sc.WindowStyle = 7  # Minimized — wscript van khong hien console cua app
$sc.Description = "Auto Login Facebook"
$sc.IconLocation = "$ico,0"
$sc.Save()

Write-Host "[OK] Shortcut: $shortcutPath"
Write-Host "     Target: wscript.exe $vbs"
