# Releasing 5graft updates

## App version and release

The root `version.txt`, alongside `README.md` and `LICENSE`, is the single source of the app version. The initial version is `1`; subsequent releases use `2`, `3`, etc. Python package metadata, the Projects menu, application metadata, and startup logs use this file. GitHub release tags must match it, with an optional `v` prefix (prefer `v1`, `v2`, etc.). Decimal versions and prerelease suffixes are not supported by this numbering policy.

## Publishing a release

Increment `version.txt` and push it to `main`. The [Release workflow](../.github/workflows/release.yml) then:

1. Checks that the version is a whole number greater than the latest published release. A version that is already published does nothing; a draft left by a failed run is deleted and rebuilt.
2. On a Windows runner, runs the tests and the [frozen smoke check](#frozen-smoke-check), downloads the previous release's update feed so Velopack can make a delta update, and builds and packs with `scripts\release_windows.ps1`.
3. Uploads the `5graft-win-Setup.exe` installer, the update packages, and the feed to a draft release tagged `vN`, built from the pushed commit.
4. Labels the assets so `5graft-win-Setup.exe` reads as the download and the rest as updater files, then publishes the draft as the latest stable release. The notes start with the download section from `.github/release-notes.md` (edit its wording there; `{version}` and `{repository}` are filled in), followed by GitHub's generated changes. GitHub creates the tag and attaches the matching source archive.

Labels change only what the release page shows; downloads keep their file names, which Velopack's updater matches. A new kind of asset publishes with a warning until it gets a label in the workflow. `https://github.com/GitGetGot415/5graft/releases/latest/download/5graft-win-Setup.exe` always downloads the newest release's installer.

Nothing is published unless every build succeeds, so existing copies never see a partial release. Follow a run under the repository's **Actions** tab; a failed Windows build keeps its `release.log` as a run artifact. To publish the current `version.txt` without a new push, such as the first release or a retry, run the workflow manually from **Actions > Release > Run workflow**. Do not change the project format for a bug fix or feature that leaves saved project data unchanged. Complete the signing and dependency-notice work below before relying on releases publicly.

## Building locally

The workflow uses the same script as a local build. On Windows, after setting the version, run this from the repository folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\release_windows.ps1
```

This creates `.venv` if needed using the Python 3.13 launcher, installs `.[dev]`, restores the `vpk` version pinned in `dotnet-tools.json`, builds the production application, and packs it with [Velopack](https://docs.velopack.io/) into `dist\releases`. It does not run tests or frozen smoke checks; run those separately when needed. Python 3.13 x64 and the .NET SDK must be installed. It stops on any failure, restores the original working directory, and does not commit, push, or publish anything.

`dist\releases` holds what a GitHub release needs:

- `5graft-win-Setup.exe`: the only download; there is no portable ZIP (`--noPortable`). It installs 5graft for the current user, without administrator access, into `%LocalAppData%\5graft`: Velopack's `Update.exe`, which installs updates, and the app in `current\`. It registers an uninstaller under **Settings > Apps > Installed apps**, adds only a Start menu shortcut (`--shortcuts StartMenuRoot`), and starts 5graft, whose first-run setup (`setup_wizard.py`) offers a desktop shortcut and the `.5graft` file association. Uninstalling deletes the install folder and the shortcuts pointing into it; 5graft's before-uninstall hook also removes the file association and the settings and logs in `%AppData%\5graft` (`install.py`).
- `5graft-<N>.0.0-full.nupkg`, any `5graft-<N>.0.0-delta.nupkg`, `releases.win.json`, and `RELEASES`: the update packages and feed that existing copies download. `assets.win.json` is vpk's list of files to upload and is not uploaded itself.

Velopack requires semantic versions, so `version.txt`'s `N` is packed as `N.0.0`. The package ID `5graft` names the update packages; never change it after a public release, or existing copies stop receiving updates. vpk names the installer `5graft-win-Setup.exe` after the package ID and the default `win` channel; the release labels and notes rely on that name. Keep earlier versions in `dist\releases`: the next pack makes a delta update from the newest one there and refuses a version that is not newer. Install and try `5graft-win-Setup.exe` before uploading, then uninstall it.

Use `-SkipInstall` for an existing environment with development dependencies and dotnet tools already restored; otherwise installation needs internet access. Use `-ReplaceRelease` to rebuild a version that is already packed; the new packages replace all of `dist\releases` only after all checks and packaging succeed, so earlier versions and deltas are dropped. Signing and corresponding-source/dependency notices still need to be completed for public distribution.

For a double-click launch, use `scripts\release_windows.cmd`; it keeps the window open until you press a key. Every run saves complete output and the failing step to `build\release-runs\<run-id>\release.log`, including installation and build output; the 10 most recent runs are kept. If the script fails, inspect the log's final error rather than assuming normal PyInstaller INFO/WARNING messages are failures.

On macOS, after setting the version, run this from the repository folder:

```sh
sh scripts/release_macos.sh
```

This creates `.venv` with Python 3.13 if needed, installs `.[dev]`, builds the app, and packages the complete bundle as `dist/5graft-v<version>-macos-arm64.zip` or `dist/5graft-v<version>-macos-x64.zip` according to the build machine. It does not run tests or frozen smoke checks; run those separately when needed. Run it separately on Apple Silicon and Intel for both downloads. Use `--skip-install` with an existing environment or `--replace-archive` to replace an existing ZIP after checks pass. The script does not sign, notarize, commit, push, or publish; complete signing and notarization before public distribution.

The workflow does not build macOS yet. Until it does, attach macOS ZIPs to the published release by hand, with explicit platform names such as `5graft-v2-macos-arm64.zip` and `5graft-v2-macos-x64.zip`. Keep older releases available.

Installed Windows copies use Velopack's GitHub source: it reads `releases.win.json` from the newest published stable release, downloads the delta (or full) package in the background, and verifies it against the feed's checksums. The user chooses **Yes** (restart and install), **Later** (install when 5graft closes), or **No**; a declined download is kept and offered again at the next startup check. The update installs only after 5graft exits; `Update.exe` replaces the files and the old version keeps working if that fails. Other copies (macOS, source runs, and the bare `dist\5graft` folder) query GitHub's latest stable release endpoint and link to the release page, so release tags must still be `vN`. A commit, tag alone, draft, or prerelease does not advertise an update. The public repository and published release must be accessible without authentication; never bundle a GitHub token.

To test updates before publishing, install the previous version's `5graft-win-Setup.exe` into a temporary folder with `--installto <folder>`, pack the new version into a copy of that feed, and start the installed `current\5graft.exe` with `FIVEGRAFT_UPDATE_SOURCE` set to the feed folder; it checks there instead of GitHub. Uninstall it from **Installed apps** afterwards.

## Frozen smoke check

`scripts/smoke.spec` builds the production spec with the same entry point, resources, and exclusions, adding a console and a test-only runtime hook (`scripts/package_smoke_hook.py`). Production builds never include the hook. The hook uses temporary preferences and projects, disables automatic update checks, and exits with a failure status if a check fails. It covers frozen startup and version metadata, bundled fonts, icons, and notices, visible dialogs with appearance and font changes, the code workspace and timeline, project and PNG round trips, still-image and SVG imports, APNG/GIF import and export, MP4 import and export with audio through the bundled FFmpeg, and Qt Multimedia audio loading. Optional `.5graft` arguments open the first project through normal startup and validate all supplied projects.

On Windows:

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean scripts\smoke.spec
$env:QT_QPA_PLATFORM = 'offscreen'
.\dist\5graft-smoke\5graft-smoke.exe
```

On macOS:

```sh
.venv/bin/python -m PyInstaller --noconfirm --clean scripts/smoke.spec
QT_QPA_PLATFORM=offscreen dist/5graft-smoke.app/Contents/MacOS/5graft-smoke
```

`scripts/audit_bundle.py` reports a distribution's total size, component totals, and largest files without changing it, for example `python scripts/audit_bundle.py dist/5graft` (or `dist/5graft.app`). On Windows, the spec leaves out Qt's QML, Quick, PDF, virtual keyboard, and software OpenGL files, which 5graft does not use; the build stops if a kept file still links one. Signing, installing and uninstalling, and physical microphone capture are separate release checks.

## Before making the repository public

Review tracked files and Git history for credentials, personal paths, recordings, and private projects. Ignore rules protect future additions; they do not remove files already committed or erase history. Local projects, release logs, build output, environment files, and signing credentials should stay outside the published source.

Review GitHub-hosted issues, pull requests, Actions logs, and artifacts separately; a local source review does not inspect them. [GitHub's repository visibility guide](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility) describes what becomes public when visibility changes.

Before publishing binary downloads, complete the dependency notices and corresponding-source work below. Passing tests and generating the installer verifies the build; it does not complete distribution requirements. Check the installed app for the full required license texts, and give the release notes clear links to the matching 5graft source and required dependency source.

## License and source distribution

5graft's own source and supplied icon assets use [GPL-3.0-only](../LICENSE). Include the full `LICENSE` and applicable third-party notices with each distribution; the PyInstaller spec bundles 5graft's license automatically. For binary downloads distributed through GitHub, provide the matching GPL corresponding source alongside them with clear download instructions, including the build scripts and resources needed to build that release. Keep the source tied to the exact release tag. See [GPLv3 section 6](https://www.gnu.org/licenses/gpl-3.0.html#section6) for source distribution terms.

The shared PyInstaller spec automatically collects dependency license texts and a version/checksum inventory into `docs/licenses` inside the packaged app. On Windows this is `5graft/_internal/docs/licenses`; on macOS it is `5graft.app/Contents/Resources/docs/licenses`. It works for direct builds and both release scripts without network access. The frozen smoke check verifies every inventoried file. Refresh the checked-in notices and `docs/licenses/SOURCES.json` when changing Qt or W95FA; a mismatch stops the build.

Bundled dependencies keep their own licenses. In particular, 5graft's source archive does not supply FFmpeg's corresponding source; handle the exact bundled FFmpeg build and any additional codec/platform notices as described in [third-party notices](THIRD_PARTY_NOTICES.md). Including license texts does not provide corresponding source.

## Project format

`SCHEMA_VERSION` in `project_io.py` numbers the saved project format independently of the app version. A project with a different format is rejected without being overwritten; a newer one points the user to Check for updates.

5graft has not been publicly released, so the format can change freely without conversions or compatibility fixtures. Once the first public release ships, users' projects must keep opening: before publishing a changed format, add an explicit in-memory conversion from each earlier public format, keep a fixture archive for each, and only then increment `SCHEMA_VERSION`.
