<#
.SYNOPSIS
Prepare the Windows x64 download and update packages without publishing them.
.DESCRIPTION
Creates the Python 3.13 virtual environment if needed, installs development
dependencies and the pinned vpk tool, builds the app, and packs it with
Velopack into dist\releases: the 5graft-win-Setup.exe installer download and the
full and delta update packages with their feed. There is no portable download. Run
from any directory. Earlier versions in dist\releases are kept so delta
updates can be generated against them. Full output is saved under build\release-runs. Tests and frozen smoke
checks are run separately.
.PARAMETER SkipInstall
Use the existing virtual environment and restored dotnet tools without installing.
.PARAMETER ReplaceRelease
Rebuild a version already in dist\releases. The new packages replace the whole
folder only after all checks and packaging succeed, so earlier versions and
deltas are dropped.
#>
[CmdletBinding()]
param(
    [switch]$SkipInstall,
    [switch]$ReplaceRelease
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$runId = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N')
$runFolder = Join-Path $projectRoot ("build\release-runs\" + $runId)
New-Item -ItemType Directory -Path $runFolder -Force | Out-Null
# Keep the 10 most recent run logs, including this one.
Get-ChildItem -LiteralPath (Split-Path -Parent $runFolder) -Directory |
    Sort-Object CreationTime -Descending | Select-Object -Skip 10 |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
$logPath = Join-Path $runFolder 'release.log'
$releaseLog = [System.IO.StreamWriter]::new($logPath, $false, [System.Text.UTF8Encoding]::new($false))
$releaseLog.AutoFlush = $true

# Velopack names the update packages after this ID, and copies only update from
# releases with the same ID. Never change it after a public release.
$packId = '5graft'
# vpk names the installer <ID>-<channel>-Setup.exe; the default channel is win.
$downloadName = "$packId-win-Setup.exe"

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
$stagedReleases = $null
$locationPushed = $false
try {
    Write-ReleaseMessage "Release log: $logPath"
    if ($env:OS -ne 'Windows_NT') {
        throw 'This script builds Windows x64 releases; run it on Windows.'
    }
    if (-not (Get-Command -Name 'dotnet' -CommandType Application -ErrorAction SilentlyContinue)) {
        throw 'The .NET SDK is required to run Velopack''s vpk tool. Install it from https://dotnet.microsoft.com/download.'
    }
    $pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
    $releaseVersion = (Get-Content -LiteralPath (Join-Path $projectRoot 'version.txt') -Raw).Trim()
    # The same rule as src/fivegraft/versioning.py: MAJOR.MINOR.PATCH, no leading zeros or suffixes.
    if ($releaseVersion -notmatch '^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$' -or $releaseVersion -eq '0.0.0') {
        throw 'version.txt must contain a version such as 1.0.1; see docs/RELEASING.md.'
    }
    $packVersion = $releaseVersion
    $distributionRoot = Join-Path $projectRoot 'dist'
    $appFolder = Join-Path $distributionRoot '5graft'
    $releasesFolder = Join-Path $distributionRoot 'releases'
    $fullPackage = Join-Path $releasesFolder "$packId-$packVersion-full.nupkg"
    if ((Test-Path -LiteralPath $fullPackage) -and -not $ReplaceRelease) {
        throw "Version $releaseVersion is already packed in $releasesFolder. Increment version.txt or use -ReplaceRelease."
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
        Invoke-ReleaseStep -Step 'Restoring the pinned vpk tool...' -File 'dotnet' -Arguments @('tool', 'restore')
    }

    Invoke-ReleaseStep -Step 'Building the production application...' -File $pythonExe -Arguments @('-m', 'PyInstaller', '--noconfirm', '--clean', 'scripts\5graft.spec')
    # Detect an edit during the build rather than labelling the release incorrectly.
    $bundledVersion = (Get-Content -LiteralPath (Join-Path $appFolder '_internal\version.txt') -Raw).Trim()
    if ($bundledVersion -ne $releaseVersion) {
        throw 'The version changed during the build. Run the script again.'
    }
    foreach ($required in @('5graft.exe', '_internal\LICENSE', '_internal\velopack\velopack.pyd', '_internal\docs\licenses\INVENTORY.json')) {
        if (-not (Test-Path -LiteralPath (Join-Path $appFolder $required))) { throw "The built application is missing $required." }
    }

    # A replacement starts from an empty folder; otherwise vpk adds to the
    # existing releases, makes deltas from the previous one, and refuses to pack
    # a version that is not newer than every release already there.
    $packOutput = $releasesFolder
    if ($ReplaceRelease) {
        $stagedReleases = Join-Path $distributionRoot ('.5graft-releases-' + [Guid]::NewGuid().ToString('N'))
        $packOutput = $stagedReleases
    }
    Invoke-ReleaseStep -Step 'Packing the download and update packages...' -File 'dotnet' -Arguments @(
        'tool', 'run', 'vpk', 'pack',
        '--packId', $packId, '--packVersion', $packVersion, '--runtime', 'win-x64',
        '--packDir', $appFolder, '--mainExe', '5graft.exe',
        '--packTitle', '5graft', '--packAuthors', 'GitGetGot415',
        '--icon', (Join-Path $projectRoot 'build\5graft-icon.ico'),
        '--outputDir', $packOutput, '--noPortable',
        # Setup creates only the Start menu entry; the first-run wizard offers the desktop shortcut.
        '--shortcuts', 'StartMenuRoot')
    foreach ($required in @($downloadName, "$packId-$packVersion-full.nupkg", 'releases.win.json')) {
        if (-not (Test-Path -LiteralPath (Join-Path $packOutput $required))) { throw "Velopack did not produce $required." }
    }
    if ($ReplaceRelease) {
        if (Test-Path -LiteralPath $releasesFolder) { Remove-Item -LiteralPath $releasesFolder -Recurse -Force }
        Move-Item -LiteralPath $stagedReleases -Destination $releasesFolder
        $stagedReleases = $null
    }
    Write-ReleaseMessage "Ready to upload from: $releasesFolder"
    Write-ReleaseMessage "Install and try $downloadName before publishing. Signing and dependency source/notices remain release tasks."
} catch {
    $releaseExitCode = 1
    Write-ReleaseMessage "FAILED: $($_.Exception.Message)"
    $releaseLog.WriteLine(($_ | Out-String))
    Write-Host "Full details are saved in: $logPath" -ForegroundColor Red
} finally {
    if ($null -ne $stagedReleases -and (Test-Path -LiteralPath $stagedReleases)) {
        Remove-Item -LiteralPath $stagedReleases -Recurse -Force
    }
    if ($locationPushed) { Pop-Location }
    $releaseLog.Dispose()
}
exit $releaseExitCode
