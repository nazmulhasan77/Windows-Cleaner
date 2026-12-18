#Requires -Version 5.1
<#
.SYNOPSIS
    Build a standalone Windows Cleaner executable with PyInstaller.

.EXAMPLE
    .\build_app.ps1
    .\build_app.ps1 -Zip -Version v1.0.0
#>
[CmdletBinding()]
param(
    [switch]$Zip,
    [string]$Version = "1.0.0"
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
Set-Location $root
$Version = $Version.TrimStart('v')

Write-Host "Building Windows Cleaner (v$Version)..." -ForegroundColor Cyan

Write-Host "Installing dependencies..."
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller

$icon = Join-Path $root 'assets\icon.ico'
$pyArgs = @(
    '--noconfirm', '--clean', '--windowed', '--onefile',
    '--name', 'Windows Cleaner',
    (Join-Path $root 'src\main.py')
)
if (Test-Path $icon) { $pyArgs += @('--icon', $icon) }

python -m PyInstaller @pyArgs

$exe = Join-Path $root 'dist\Windows Cleaner.exe'
if (-not (Test-Path $exe)) {
    throw "Build failed: $exe was not created."
}
Write-Host "Built: $exe" -ForegroundColor Green

if ($Zip) {
    $zipPath = Join-Path $root 'Windows-Cleaner.zip'
    if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
    Compress-Archive -Path $exe, (Join-Path $root 'win_clean.ps1') -DestinationPath $zipPath
    Write-Host "Created: $zipPath" -ForegroundColor Green
}
