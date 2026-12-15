# Absolute so PyInstaller can also run this file directly as the app's entry script.
from fivegraft.app import main

raise SystemExit(main())
