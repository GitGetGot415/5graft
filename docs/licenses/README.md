# Bundled dependency licenses

The build includes this directory and copies license files from the installed Python interpreter and dependency wheels. `INVENTORY.json`, generated during packaging, identifies their versions, file names, checksums, and the actual FFmpeg executable's build configuration. Windows puts these files in `5graft/_internal/docs/licenses`; macOS puts them in the app bundle's `Contents/Resources/docs/licenses`.

`SOURCES.json` records upstream URLs and SHA-256 hashes for the checked-in files. The Qt and Qt for Python snapshots use version 6.8.3. Qt's snapshot includes upstream license texts and third-party attribution records from qtbase, qtdeclarative, qtmultimedia, qtsvg, qtimageformats, qtvirtualkeyboard, and qtwebengine. It includes records for optional components and platforms that may not be present in a particular build. The bindings' commercial-license notices are preserved as upstream material; their presence does not mean 5graft has a commercial Qt license.

W95FA's OFL and readme are copied unchanged from the publisher's download, whose OTF matches `fonts/W95F.otf`. The placeholder copyright fields in the original OFL file are preserved. Roboto's supplied notice remains in `../ROBOTO_NOTICE.txt`.

Builds require matching Qt notices and an unchanged W95FA font. Qt wheels that omit license files use the verified Qt for Python snapshot for the installed version; any wheel notices present are also retained. When changing those dependencies, refresh the upstream texts, attribution records, URLs, and checksums before building. License collection does not access the network. Python's installed license is preferred because installers can append additional notices; the CPython 3.13.7 source license is a fallback only for that interpreter version.

License inclusion does not supply corresponding source. Before publishing, provide the required source for the exact Qt/FFmpeg binaries and check any additional codec libraries or platform-specific components against the actual build configuration. See `../THIRD_PARTY_NOTICES.md` and the repository's release guide.
