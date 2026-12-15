# Releasing 5graft updates

## App version and release

The root `version.txt`, alongside `README.md` and `LICENSE`, is the single source of the app version. The initial version is `1`; subsequent releases use `2`, `3`, etc. Python package metadata, the Projects menu, application metadata, and startup logs use this file. GitHub release tags must match it, with an optional `v` prefix (prefer `v1`, `v2`, etc.). Decimal versions and prerelease suffixes are not supported by this numbering policy.

On Windows, after setting the version, run this from the repository folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\release_windows.ps1
```

This creates `.venv` if needed using the Python 3.13 launcher, installs `.[dev]`, builds the production application, and packages the entire folder as `dist\5graft-v<version>-windows-x64.zip`. It does not run tests or frozen smoke checks; run those separately when needed. Python 3.13 x64 must be installed. It stops on any failure, restores the original working directory, and does not commit, push, or publish anything. Extract and try the resulting ZIP before uploading it to the GitHub release.

Use `-SkipInstall` for an existing environment with development dependencies already installed; otherwise installation needs internet access. Existing ZIPs are preserved by default. Use `-ReplaceArchive` to rebuild the same version; the prior ZIP is replaced only after all checks and packaging succeed. Signing and corresponding-source/dependency notices still need to be completed for public distribution.

For a double-click launch, use `scripts\release_windows.cmd`; it keeps the window open until you press a key. Every run saves complete output and the failing step to `build\release-runs\<run-id>\release.log`, including installation and build output. If the script fails, inspect the log's final error rather than assuming normal PyInstaller INFO/WARNING messages are failures.

On macOS, after setting the version, run this from the repository folder:

```sh
sh scripts/release_macos.sh
```

This creates `.venv` with Python 3.13 if needed, installs `.[dev]`, builds the app, and packages the complete bundle as `dist/5graft-v<version>-macos-arm64.zip` or `dist/5graft-v<version>-macos-x64.zip` according to the build machine. It does not run tests or frozen smoke checks; run those separately when needed. Run it separately on Apple Silicon and Intel for both downloads. Use `--skip-install` with an existing environment or `--replace-archive` to replace an existing ZIP after checks pass. The script does not sign, notarize, commit, push, or publish; complete signing and notarization before public distribution.

For each release:

1. Increment the root `version.txt` before building. Do not change the project format for a bug fix or feature that leaves saved project data unchanged.
2. Run the tests, the production build described in the README, and the [frozen smoke check](#frozen-smoke-check). Build and verify each supported platform and architecture separately. Complete the signing and dependency-notice work before public distribution.
3. Package the entire Windows distribution folder or macOS app bundle. Give downloads explicit platform names, such as `5graft-v2-windows-x64.zip`, `5graft-v2-macos-arm64.zip`, and `5graft-v2-macos-x64.zip`.
4. Prepare a GitHub release in `GitGetGot415/5graft` with the matching tag and release notes. Upload the downloads while it is a draft, then publish it as a stable release and mark it as latest. Keep older releases available.

The updater queries GitHub's latest published stable release endpoint. A commit, tag alone, draft, or prerelease does not advertise an update. The public repository and published release must be accessible without authentication; never bundle a GitHub token. There is no separate online `version.txt` to maintain. The app opens the release page for users to choose the appropriate download; it does not replace its running executable.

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

`scripts/audit_bundle.py` reports a distribution's total size, component totals, and largest files without changing it, for example `python scripts/audit_bundle.py dist/5graft` (or `dist/5graft.app`). Signing, installers, and physical microphone capture are separate release checks.

## Before making the repository public

Review tracked files and Git history for credentials, personal paths, recordings, and private projects. Ignore rules protect future additions; they do not remove files already committed or erase history. Keep the public compatibility fixture in `tests/fixtures/`; its audio is generated silence. Local projects, migration backups, release logs, build output, environment files, and signing credentials should stay outside the published source.

Review GitHub-hosted issues, pull requests, Actions logs, and artifacts separately; a local source review does not inspect them. [GitHub's repository visibility guide](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility) describes what becomes public when visibility changes.

Before publishing binary downloads, complete the dependency notices and corresponding-source work below. Passing tests and generating a ZIP verifies the build; it does not complete distribution requirements. Check the extracted ZIP for the full required license texts, and give the release notes clear links to the matching 5graft source and required dependency source.

## License and source distribution

5graft's own source and supplied icon assets use [GPL-3.0-only](../LICENSE). Include the full `LICENSE` and applicable third-party notices with each distribution; the PyInstaller spec bundles 5graft's license automatically. For binary downloads distributed through GitHub, provide the matching GPL corresponding source alongside them with clear download instructions, including the build scripts and resources needed to build that release. Keep the source tied to the exact release tag. See [GPLv3 section 6](https://www.gnu.org/licenses/gpl-3.0.html#section6) for source distribution terms.

The shared PyInstaller spec automatically collects dependency license texts and a version/checksum inventory into `docs/licenses` inside the packaged app. On Windows this is `5graft/_internal/docs/licenses`; on macOS it is `5graft.app/Contents/Resources/docs/licenses`. It works for direct builds and both release scripts without network access. The frozen smoke check verifies every inventoried file. Refresh the checked-in notices and `docs/licenses/SOURCES.json` when changing Qt or W95FA; a mismatch stops the build.

Bundled dependencies keep their own licenses. In particular, 5graft's source archive does not supply FFmpeg's corresponding source; handle the exact bundled FFmpeg build and any additional codec/platform notices as described in [third-party notices](THIRD_PARTY_NOTICES.md). Including license texts does not provide corresponding source.

## Public project format

`SCHEMA_VERSION` in `project_io.py` starts at public format `1`. Its numbering is independent of the app version. For example, app version 3 can still read and write project format 1.

Unpublished development schemas are not part of the public compatibility contract. Public format 1 is the first supported project format.

Once format 1 is published, preserve users' ability to open it. Before publishing a changed saved format:

- Add an explicit conversion from the previous public format and keep earlier public conversions. Include changes to saved code-block definitions and values in this review, even if the outer JSON fields do not change.
- Convert in memory without modifying the input archive. Saving an upgraded project must preserve an original copy and clearly tell the user about the conversion.
- Keep representative fixture archives for every supported public format and test their pixels, sound bytes, code, and playback after conversion.
- Increment the format only when those conversions and tests exist. Never make an older format number refer to a new incompatible structure.

Format 1 currently has no earlier public format to convert. A project with a newer format is rejected with guidance to check for a newer app; its contents are not overwritten.

`tests/fixtures/public-format-1.5graft` is a fixed archive with two costumes, exact RGBA values including transparent colored pixels, sound data, and timed code. Its regression test verifies loading, playback, and resaving. Keep this fixture unchanged when adding new formats.
