<#
.SYNOPSIS
Prepare a tested Windows x64 release ZIP without publishing it.
.DESCRIPTION
Creates the Python 3.13 virtual environment if needed, installs development
dependencies, runs tests and frozen smoke checks, builds the app, and packages
the complete distribution. Run from any directory. Existing archives are
preserved unless -ReplaceArchive is specified. Full output is saved under
build\release-runs; tests use a fresh temporary directory for each run.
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
$projectRoot = Split-Path -Parent $PSScriptRoot
$runId = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N')
$runFolder = Join-Path $projectRoot ("build\release-runs\" + $runId)
New-Item -ItemType Directory -Path $runFolder -Force | Out-Null
$logPath = Join-Path $runFolder 'release.log'
$releaseLog = [System.IO.StreamWriter]::new($logPath, $false, [System.Text.UTF8Encoding]::new($false))
$releaseLog.AutoFlush = $true

function Write-ReleaseMessage {
    param([string]$Message)
    $releaseLog.WriteLine($Message)
    Write-Host $Message
}

function Invoke-ReleaseStep {
    param([string]$Step, [string]$File, [string[]]$Arguments, [string]$InputText)
    Write-ReleaseMessage $Step
    # Resolve before changing error handling so a missing executable is fatal.
    $command = Get-Command -Name $File -CommandType Application -ErrorAction Stop
    $savedErrorAction = $ErrorActionPreference
    try {
        # Windows PowerShell wraps redirected native stderr in ErrorRecords.
        # PyInstaller's INFO output on stderr is normal; use the actual exit code.
        $ErrorActionPreference = 'Continue'
        if ($PSBoundParameters.ContainsKey('InputText')) {
            $InputText | & $command.Source @Arguments 2>&1 | ForEach-Object { Write-ReleaseMessage $_.ToString() }
        } else {
            & $command.Source @Arguments 2>&1 | ForEach-Object { Write-ReleaseMessage $_.ToString() }
        }
        $stepExitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $savedErrorAction
    }
    if ($stepExitCode -ne 0) { throw "$Step failed (exit code $stepExitCode)." }
}

$releaseExitCode = 0
$originalQtPlatform = $env:QT_QPA_PLATFORM
$stagedArchive = $null
$locationPushed = $false
try {
    Write-ReleaseMessage "Release log: $logPath"
    if ($env:OS -ne 'Windows_NT') {
        throw 'This script builds Windows x64 releases. Build macOS releases on macOS.'
    }
    $pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
    $releaseVersion = (Get-Content -LiteralPath (Join-Path $projectRoot 'version.txt') -Raw).Trim()
    if ($releaseVersion -notmatch '^[1-9][0-9]{0,8}$') {
        throw 'version.txt must contain a positive whole number, such as 1 or 2.'
    }
    $distributionRoot = Join-Path $projectRoot 'dist'
    $appFolder = Join-Path $distributionRoot '5graft'
    $archivePath = Join-Path $distributionRoot "5graft-v${releaseVersion}-windows-x64.zip"
    if ((Test-Path -LiteralPath $archivePath) -and -not $ReplaceArchive) {
        throw "Archive already exists: $archivePath. Move it elsewhere, increment the version, or use -ReplaceArchive."
    }

    Push-Location $projectRoot
    $locationPushed = $true
    if (-not (Test-Path -LiteralPath $pythonExe)) {
        if ($SkipInstall) {
            throw '-SkipInstall requires an existing .venv with development dependencies installed.'
        }
        Invoke-ReleaseStep -Step 'Creating the Python 3.13 virtual environment...' -File 'py' -Arguments @('-3.13', '-m', 'venv', '.venv')
    }
    $platformCheck = @'
import sys, sysconfig
if sys.version_info[:2] != (3, 13) or sysconfig.get_platform() != 'win-amd64':
    sys.exit('Windows releases require Python 3.13 x64 in .venv.')
'@
    Invoke-ReleaseStep -Step 'Checking Python version and architecture...' -File $pythonExe -Arguments @('-') -InputText $platformCheck

    if (-not $SkipInstall) {
        Invoke-ReleaseStep -Step 'Installing development dependencies...' -File $pythonExe -Arguments @('-m', 'pip', 'install', '-e', '.[dev]')
    }

    $env:QT_QPA_PLATFORM = 'offscreen'
    # pytest deletes an explicit basetemp if it exists. This fresh, unique path
    # belongs to this run and must not point at the user's shared temp folders.
    $testTemp = [System.IO.Path]::GetFullPath((Join-Path $runFolder 'test-temp'))
    $runPrefix = [System.IO.Path]::GetFullPath($runFolder) + [System.IO.Path]::DirectorySeparatorChar
    if (-not $testTemp.StartsWith($runPrefix, [System.StringComparison]::OrdinalIgnoreCase) -or (Test-Path -LiteralPath $testTemp)) {
        throw 'The release test temporary directory must be a new directory within this run folder.'
    }
    Invoke-ReleaseStep -Step 'Running the test suite...' -File $pythonExe -Arguments @('-m', 'pytest', '-q', '--tb=short', '--basetemp', $testTemp)

    Invoke-ReleaseStep -Step 'Building the frozen smoke application...' -File $pythonExe -Arguments @('-m', 'PyInstaller', '--noconfirm', '--clean', 'scripts\smoke.spec')
    Invoke-ReleaseStep -Step 'Running frozen smoke checks...' -File (Join-Path $distributionRoot '5graft-smoke\5graft-smoke.exe') -Arguments @('tests\fixtures\public-format-1.5graft')

    Invoke-ReleaseStep -Step 'Building the production application...' -File $pythonExe -Arguments @('-m', 'PyInstaller', '--noconfirm', '--clean', 'scripts\5graft.spec')
    # Detect an edit during the build rather than labelling the archive incorrectly.
    $bundledVersion = (Get-Content -LiteralPath (Join-Path $appFolder '_internal\version.txt') -Raw).Trim()
    if ($bundledVersion -ne $releaseVersion) {
        throw 'The version changed during the build. Run the script again.'
    }

    Write-ReleaseMessage 'Packaging the complete application folder...'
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
        foreach ($required in @('5graft/5graft.exe', '5graft/_internal/LICENSE', '5graft/_internal/version.txt', '5graft/_internal/docs/licenses/INVENTORY.json')) {
            if ($null -eq $zip.GetEntry($required)) { throw "Release archive is missing $required." }
        }
    } finally {
        $zip.Dispose()
    }
    if (Test-Path -LiteralPath $archivePath) {
        if (-not $ReplaceArchive) { throw "Archive was created by another process: $archivePath." }
        # PowerShell converts $null to an empty string for .NET string arguments.
        [System.IO.File]::Replace($stagedArchive, $archivePath, [System.Management.Automation.Language.NullString]::Value)
    } else {
        Move-Item -LiteralPath $stagedArchive -Destination $archivePath
    }
    $stagedArchive = $null
    Write-ReleaseMessage "Ready to upload: $archivePath"
    Write-ReleaseMessage 'Extract and try the ZIP before publishing. Signing and dependency source/notices remain release tasks.'
} catch {
    $releaseExitCode = 1
    Write-ReleaseMessage "FAILED: $($_.Exception.Message)"
    $releaseLog.WriteLine(($_ | Out-String))
    Write-Host "Full details are saved in: $logPath" -ForegroundColor Red
} finally {
    $env:QT_QPA_PLATFORM = $originalQtPlatform
    if ($null -ne $stagedArchive -and (Test-Path -LiteralPath $stagedArchive)) {
        Remove-Item -LiteralPath $stagedArchive
    }
    if ($locationPushed) { Pop-Location }
    $releaseLog.Dispose()
}
exit $releaseExitCode
