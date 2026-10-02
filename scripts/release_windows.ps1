<#
.SYNOPSIS
Prepare a tested Windows x64 release ZIP without publishing it.
.DESCRIPTION
Creates the Python 3.13 virtual environment if needed, installs development
dependencies, runs tests and frozen smoke checks, builds the app, and packages
the complete distribution. Run from any directory. Existing archives are
preserved unless -ReplaceArchive is specified.
.PARAMETER SkipInstall
Use the existing virtual environment without installing dependencies.
.PARAMETER ReplaceArchive
Replace an existing archive only after all checks and packaging succeed.
#>
[CmdletBinding()]
param(
    [switch]$SkipInstall,
    [switch]$ReplaceArchive
)

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') {
    throw 'This script builds Windows x64 releases. Build macOS releases on macOS.'
}
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$releaseVersion = (Get-Content -LiteralPath (Join-Path $projectRoot 'src\fivegraft\version.txt') -Raw).Trim()
if ($releaseVersion -notmatch '^[1-9][0-9]{0,8}$') {
    throw 'version.txt must contain a positive whole number, such as 1 or 2.'
}
$distributionRoot = Join-Path $projectRoot 'dist'
$appFolder = Join-Path $distributionRoot '5graft'
$archivePath = Join-Path $distributionRoot "5graft-v${releaseVersion}-windows-x64.zip"
if ((Test-Path -LiteralPath $archivePath) -and -not $ReplaceArchive) {
    throw "Archive already exists: $archivePath. Move it elsewhere, increment the version, or use -ReplaceArchive."
}

$originalQtPlatform = $env:QT_QPA_PLATFORM
$stagedArchive = $null
Push-Location $projectRoot
try {
    if (-not (Test-Path -LiteralPath $pythonExe)) {
        if ($SkipInstall) {
            throw '-SkipInstall requires an existing .venv with development dependencies installed.'
        }
        Write-Host 'Creating the Python 3.13 virtual environment...'
        & py -3.13 -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
    }
    $platformCheck = @'
import sys, sysconfig
if sys.version_info[:2] != (3, 13) or sysconfig.get_platform() != 'win-amd64':
    sys.exit('Windows releases require Python 3.13 x64 in .venv.')
'@
    $platformCheck | & $pythonExe -
    if ($LASTEXITCODE -ne 0) { throw 'The virtual environment uses an unsupported Python version or architecture.' }

    if (-not $SkipInstall) {
        Write-Host 'Installing development dependencies...'
        & $pythonExe -m pip install -e '.[dev]'
        if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    }

    $env:QT_QPA_PLATFORM = 'offscreen'
    Write-Host 'Running the test suite...'
    & $pythonExe -m pytest
    if ($LASTEXITCODE -ne 0) { throw 'Tests failed; no release archive was created.' }

    Write-Host 'Building and checking the frozen application...'
    & $pythonExe -m PyInstaller --noconfirm --clean scripts\smoke.spec
    if ($LASTEXITCODE -ne 0) { throw 'Frozen smoke build failed.' }
    & (Join-Path $distributionRoot '5graft-smoke\5graft-smoke.exe') tests\fixtures\public-format-1.5graft
    if ($LASTEXITCODE -ne 0) { throw 'Frozen smoke checks failed; no release archive was created.' }

    Write-Host 'Building the production application...'
    & $pythonExe -m PyInstaller --noconfirm --clean scripts\5graft.spec
    if ($LASTEXITCODE -ne 0) { throw 'Production build failed.' }
    # Detect an edit during the build rather than labelling the archive incorrectly.
    $bundledVersion = (Get-Content -LiteralPath (Join-Path $appFolder '_internal\fivegraft\version.txt') -Raw).Trim()
    if ($bundledVersion -ne $releaseVersion) {
        throw 'The version changed during the build. Run the script again.'
    }

    Write-Host 'Packaging the complete application folder...'
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $stagedArchive = Join-Path $distributionRoot ('.5graft-release-' + [Guid]::NewGuid().ToString('N') + '.tmp')
    # Windows PowerShell's .NET framework can write backslash entry names when
    # using CreateFromDirectory. Explicit portable paths also include hidden files.
    $zip = [System.IO.Compression.ZipFile]::Open($stagedArchive, [System.IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($file in (Get-ChildItem -LiteralPath $appFolder -Recurse -File -Force)) {
            $relativePath = $file.FullName.Substring($appFolder.Length + 1).Replace('\', '/')
            [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                $zip, $file.FullName, ('5graft/' + $relativePath),
                [System.IO.Compression.CompressionLevel]::Optimal) | Out-Null
        }
    } finally {
        $zip.Dispose()
    }
    $zip = [System.IO.Compression.ZipFile]::OpenRead($stagedArchive)
    try {
        foreach ($required in @('5graft/5graft.exe', '5graft/_internal/LICENSE', '5graft/_internal/fivegraft/version.txt')) {
            if ($null -eq $zip.GetEntry($required)) { throw "Release archive is missing $required." }
        }
    } finally {
        $zip.Dispose()
    }
    if (Test-Path -LiteralPath $archivePath) {
        if (-not $ReplaceArchive) { throw "Archive was created by another process: $archivePath." }
        [System.IO.File]::Replace($stagedArchive, $archivePath, $null)
    } else {
        Move-Item -LiteralPath $stagedArchive -Destination $archivePath
    }
    $stagedArchive = $null
    Write-Host "Ready to upload: $archivePath"
    Write-Host 'Extract and try the ZIP before publishing. Signing and dependency source/notices remain release tasks.'
} finally {
    $env:QT_QPA_PLATFORM = $originalQtPlatform
    if ($null -ne $stagedArchive -and (Test-Path -LiteralPath $stagedArchive)) {
        Remove-Item -LiteralPath $stagedArchive
    }
    Pop-Location
}
