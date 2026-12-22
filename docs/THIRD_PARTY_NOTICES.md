# Third-party notices

Copyright (c) 2026 GitGetGot415. 5graft's own source and supplied icon assets are licensed under the GNU General Public License version 3.0 only (SPDX: GPL-3.0-only). The full license is included in [LICENSE](../LICENSE). Third-party components retain their respective licenses; 5graft's license does not replace their terms.

Packaged builds include these separately licensed dependencies:

- [W95FA (`fonts/W95F.otf`)](https://www.dafont.com/w95fa.font) by MadeByArne: SIL Open Font License. The publisher's unchanged [OFL text](licenses/W95FA-OFL.txt) and [readme](licenses/W95FA-README.txt) are included. The font is bundled for the application interface.
- [Roboto (`fonts/Roboto-Regular.ttf`)](https://www.dafont.com/roboto.font) is bundled as an interface font. The font file credits Google (2011) and exactly matches the file in the downloaded archive. Its accompanying [notice](licenses/Roboto-NOTICE.txt) permits using the materials to develop apps and in apps; the notice is included in packaged builds.
- [Qt for Python / PySide6](https://doc.qt.io/qtforpython-6/): open-source LGPLv3/GPLv3 alternatives, or a commercial license. Qt libraries are dynamically linked; some optional plugins use GPLv3-only terms. The build includes the version-matched [Qt license texts and third-party attribution records](licenses/Qt-6.8.3-NOTICES.txt), [Qt for Python license texts](licenses/Qt-for-Python-6.8.3-NOTICES.txt), and original wheel notices. This project does not claim a commercial Qt license.
- [Pillow](https://python-pillow.github.io/): MIT-CMU license.
- [Velopack](https://velopack.io/): MIT license ([text](licenses/Velopack-LICENSE.txt)). It provides the app's update support and the `Update.exe` included in the Windows download. Its native code includes Rust crates under permissive licenses (mostly MIT/Apache-2.0); the wheel's CycloneDX SBOM listing them is included in packaged builds.
- [Python](https://www.python.org/): Python Software Foundation License.
- [PyInstaller bootloader](https://pyinstaller.org/): GPL with a special exception for bundled applications.
- [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg): BSD 2-Clause license for its Python wrapper. Its platform wheels include an FFmpeg executable.
- [FFmpeg](https://ffmpeg.org/legal.html): the pinned `imageio-ffmpeg==0.6.0` Windows wheel used during development contains the Gyan.dev FFmpeg 7.1 essentials build. Its `-version` configuration includes `--enable-gpl --enable-version3 --enable-libx264`; this executable is GPLv3 and includes separately licensed codec libraries. The Windows wheel was checked for H.264 (`libx264`) and AAC encoding. A distributed build must include the applicable FFmpeg and codec license texts, copyright notices, and corresponding source or source offer required by those licenses. The `imageio-ffmpeg` wrapper's BSD license does not change the executable's license.

The shared packaging spec automatically includes [dependency license texts](licenses/README.md), license files from installed dependency wheels, the interpreter's license, OpenSSL's license, and FFmpeg's own license/build output. A generated `docs/licenses/INVENTORY.json` records versions and checksums. The same collection runs for production and smoke builds; the installer contains the complete resulting app folder.

Before publishing binary downloads, review the exact bundled components, including FFmpeg's additional codec libraries, and provide their required corresponding source. Automatic license-text collection does not provide that source or establish that every platform-specific component has been audited. Local development builds do not need signing credentials.
