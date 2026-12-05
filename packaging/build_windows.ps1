# Build Tessera for Windows.
#
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1 [-Python <path>] [-WithModels <folder>] [-Installer]
#
# Produces:
#   dist\Tessera\Tessera.exe          the app folder (portable; zip it to share)
#   dist\Tessera-<ver>-windows.zip    the same, zipped
#   dist\Tessera-<ver>-setup.exe      an installer, with -Installer and Inno Setup 6 installed
param(
    [string]$Python = "python",
    [string]$WithModels = "",
    [switch]$Installer
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$version = & $Python -c "import sys; sys.path.insert(0,'tessera'); import config; print(config.VERSION)"
Write-Host "Building Tessera $version"

if ($WithModels) { $env:TESSERA_BUNDLE_MODELS = (Resolve-Path $WithModels).Path }
else { Remove-Item Env:TESSERA_BUNDLE_MODELS -ErrorAction SilentlyContinue }

& $Python -m PyInstaller packaging\tessera.spec --noconfirm --distpath dist --workpath build
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$zip = "dist\Tessera-$version-windows.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path dist\Tessera -DestinationPath $zip -CompressionLevel Optimal
Write-Host "Portable build: $zip"

if ($Installer) {
    $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
              "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $iscc) { throw "Inno Setup 6 not found (https://jrsoftware.org/isinfo.php)" }
    & $iscc "/DAppVersion=$version" "/DSourceDir=$root\dist\Tessera" "/O$root\dist" packaging\tessera.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
}
