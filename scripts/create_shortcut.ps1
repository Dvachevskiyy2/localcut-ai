$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$StartBat = Join-Path $Root "start.bat"

if (-not (Test-Path -LiteralPath $StartBat)) { exit 1 }

$desktop = [Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktop "LocalCut AI.lnk"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $StartBat
$shortcut.WorkingDirectory = $Root
$shortcut.Description = "LocalCut AI - local AI video editor"
$shortcut.IconLocation = "$env:SystemRoot\System32\imageres.dll,18"
$shortcut.Save()

Write-Host "Desktop shortcut created: $shortcutPath"
