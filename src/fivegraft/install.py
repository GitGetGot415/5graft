"""Where 5graft keeps user data, and desktop integration for installed copies.

Velopack's Setup.exe installs 5graft for the current user into %LocalAppData%\\5graft
(the install root, holding Update.exe and current\\5graft.exe); uninstalling deletes that
whole folder and the shortcuts pointing into it. Settings, logs, added fonts, and projects
live in a separate data folder. The install root also holds an "Uninstall 5graft" shortcut,
which opens the uninstall wizard; the wizard saves the user's choices beside it and starts
Velopack's uninstaller. Before Velopack deletes the install folder, the uninstall hook
removes the desktop shortcut and the .5graft file association, moves any .5graft projects
saved inside the install folder to Documents, and handles projects, settings, and logs as
chosen, or by the defaults when uninstalling from Installed apps. Other files the user saved
are never deleted.

Qt-free: the install, update, and uninstall hooks run before any Qt object exists and must
finish within Velopack's hook limits without showing UI.
"""

from __future__ import annotations

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

from .files import atomic_path

APP_NAME = "5graft"
SHORTCUT_NAME = "5graft.lnk"
PROJECT_EXTENSION = ".5graft"
PROJECT_PROG_ID = "5graft.Project"
CLASSES_KEY = r"Software\Classes"


def data_directory() -> Path:
    """Settings and logs, outside the install folder."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    base = os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"
    return Path(base) / APP_NAME


def projects_folder() -> Path:
    """Where new projects are saved by default. Uninstalling keeps it."""
    return data_directory() / "projects"


def user_font_folder() -> Path:
    """Fonts the user adds; outside the install folder, so updates keep them."""
    return data_directory() / "fonts"


def install_root(executable: str | Path | None = None) -> Path | None:
    """The Velopack install folder of an installed Windows copy, otherwise None."""
    if executable is None:
        if not getattr(sys, "frozen", False):
            return None
        executable = sys.executable
    executable = Path(executable)
    root = executable.parent.parent
    if executable.parent.name.casefold() == "current" and (root / "Update.exe").is_file():
        return root
    return None


def _same_path(first: str | Path, second: str | Path) -> bool:
    return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


if sys.platform == "win32":
    import winreg

    class _GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8)]

        def __init__(self, text: str):
            value = uuid.UUID(text)
            super().__init__(value.time_low, value.time_mid, value.time_hi_version,
                             (ctypes.c_ubyte * 8).from_buffer_copy(value.bytes[8:]))

    _FOLDERID_DESKTOP = _GUID("B4BFCC3A-DB2C-424C-B029-7FE99A87C641")
    _FOLDERID_DOCUMENTS = _GUID("FDD39AD0-238F-46AF-ADB4-6C85480369C7")
    _CLSID_SHELL_LINK = _GUID("00021401-0000-0000-C000-000000000046")
    _IID_SHELL_LINK_W = _GUID("000214F9-0000-0000-C000-000000000046")
    _IID_PERSIST_FILE = _GUID("0000010B-0000-0000-C000-000000000046")
    _ole32 = ctypes.OleDLL("ole32")
    _shell32 = ctypes.WinDLL("shell32")
    _ole32.CoInitializeEx.restype = ctypes.c_long  # S_FALSE and RPC_E_CHANGED_MODE are not failures here.
    _ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, wintypes.DWORD)
    _ole32.CoUninitialize.restype = None
    _ole32.CoTaskMemFree.restype = None
    _ole32.CoTaskMemFree.argtypes = (ctypes.c_void_p,)
    _ole32.CoCreateInstance.argtypes = (ctypes.POINTER(_GUID), ctypes.c_void_p, wintypes.DWORD,
                                        ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
    _shell32.SHGetKnownFolderPath.restype = ctypes.HRESULT
    _shell32.SHGetKnownFolderPath.argtypes = (ctypes.POINTER(_GUID), wintypes.DWORD, wintypes.HANDLE,
                                              ctypes.POINTER(ctypes.c_wchar_p))
    _shell32.SHChangeNotify.restype = None
    _shell32.SHChangeNotify.argtypes = (wintypes.LONG, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p)

    class _SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort),
                    ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR)]

    _shell32.SHFileOperationW.restype = ctypes.c_int
    _shell32.SHFileOperationW.argtypes = (ctypes.POINTER(_SHFILEOPSTRUCTW),)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.K32EnumProcesses.restype = wintypes.BOOL
    _kernel32.K32EnumProcesses.argtypes = (ctypes.POINTER(wintypes.DWORD), wintypes.DWORD,
                                           ctypes.POINTER(wintypes.DWORD))
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                     ctypes.POINTER(wintypes.DWORD))
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    def _method(interface, index, *argtypes, restype=ctypes.HRESULT):
        """Bind entry `index` of a COM interface's vtable; HRESULT failures raise OSError."""
        vtable = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        function = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])
        return lambda *args: function(interface, *args)


def _known_folder(folder_id) -> Path:
    """A shell folder, following redirection such as OneDrive backup."""
    path = ctypes.c_wchar_p()
    _shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(path))
    try:
        return Path(path.value)
    finally:
        _ole32.CoTaskMemFree(path)


def desktop_folder() -> Path:
    return _known_folder(_FOLDERID_DESKTOP)


def documents_folder() -> Path:
    try:
        return _known_folder(_FOLDERID_DOCUMENTS)
    except OSError:
        return Path.home() / "Documents"


@contextmanager
def _shell_link():
    """An IShellLinkW and its IPersistFile, released afterwards."""
    initialized = _ole32.CoInitializeEx(None, 0x2) in (0, 1)  # COINIT_APARTMENTTHREADED
    link = ctypes.c_void_p()
    persist = ctypes.c_void_p()
    try:
        _ole32.CoCreateInstance(ctypes.byref(_CLSID_SHELL_LINK), None, 0x1,  # CLSCTX_INPROC_SERVER
                                ctypes.byref(_IID_SHELL_LINK_W), ctypes.byref(link))
        _method(link, 0, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
            ctypes.byref(_IID_PERSIST_FILE), ctypes.byref(persist))
        yield link, persist
    finally:
        for interface in (persist, link):
            if interface:
                _method(interface, 2, restype=wintypes.ULONG)()
        if initialized:
            _ole32.CoUninitialize()


def create_shortcut(path: Path, target: Path, description: str, arguments: str = "") -> None:
    with _shell_link() as (link, persist), atomic_path(path, ".lnk") as temporary:
        _method(link, 20, wintypes.LPCWSTR)(str(target))  # SetPath
        _method(link, 11, wintypes.LPCWSTR)(arguments)  # SetArguments
        _method(link, 9, wintypes.LPCWSTR)(str(target.parent))  # SetWorkingDirectory
        _method(link, 7, wintypes.LPCWSTR)(description)  # SetDescription
        _method(link, 17, wintypes.LPCWSTR, ctypes.c_int)(str(target), 0)  # SetIconLocation
        _method(persist, 6, wintypes.LPCWSTR, wintypes.BOOL)(temporary, True)  # Save


def shortcut_details(path: Path) -> tuple[Path | None, str]:
    """A shortcut's target and its arguments."""
    with _shell_link() as (link, persist):
        _method(persist, 5, wintypes.LPCWSTR, wintypes.DWORD)(str(path), 0)  # Load, STGM_READ
        buffer = ctypes.create_unicode_buffer(32768)
        # GetPath with SLGP_RAWPATH; the find-data argument is optional.
        _method(link, 3, wintypes.LPWSTR, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)(
            buffer, len(buffer), None, 0x4)
        target = Path(buffer.value) if buffer.value else None
        _method(link, 10, wintypes.LPWSTR, ctypes.c_int)(buffer, len(buffer))  # GetArguments
        return target, buffer.value


def shortcut_target(path: Path) -> Path | None:
    return shortcut_details(path)[0]


def _read_default(key_path: str) -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, kind = winreg.QueryValueEx(key, "")
    except OSError:
        return None
    return value if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) else None


def _write_default(key_path: str, value: str) -> None:
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, value)


def _delete_tree(key_path: str) -> None:
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS)
    except FileNotFoundError:
        return
    with key:
        while True:
            try:
                child = winreg.EnumKey(key, 0)
            except OSError:
                break
            _delete_tree(rf"{key_path}\{child}")
    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_path)


def _delete_if_empty(key_path: str) -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            subkeys, values, _ = winreg.QueryInfoKey(key)
        if subkeys == 0 and values == 0:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_path)
    except FileNotFoundError:
        pass

class DesktopIntegration:
    """The desktop shortcut and .5graft file association of an installed Windows copy.

    State is read from the system rather than stored in settings, so it stays accurate
    when the user deletes the shortcut or changes the association elsewhere.
    """

    def __init__(self, executable: Path, desktop: Path, *, classes_key: str = CLASSES_KEY):
        self.executable = Path(executable)
        self.desktop = Path(desktop)
        self.classes_key = classes_key

    @classmethod
    def for_this_copy(cls) -> "DesktopIntegration | None":
        if install_root() is None:
            return None
        try:
            desktop = desktop_folder()
        except OSError:
            desktop = Path.home() / "Desktop"
        return cls(Path(sys.executable), desktop)

    @property
    def shortcut_path(self) -> Path:
        return self.desktop / SHORTCUT_NAME

    def has_shortcut(self) -> bool:
        try:
            target = shortcut_target(self.shortcut_path) if self.shortcut_path.is_file() else None
        except OSError:
            return False
        return target is not None and _same_path(target, self.executable)

    def set_shortcut(self, enabled: bool) -> None:
        if enabled:
            if not self.has_shortcut():
                create_shortcut(self.shortcut_path, self.executable, "Pixel art and code-controlled animation")
        elif self.has_shortcut():
            # Only a shortcut to this copy is removed; one the user made elsewhere is left alone.
            self.shortcut_path.unlink()

    @property
    def _open_command(self) -> str:
        return f'"{self.executable}" "%1"'

    def has_file_association(self) -> bool:
        classes = self.classes_key
        return (_read_default(rf"{classes}\{PROJECT_EXTENSION}") == PROJECT_PROG_ID and
                _read_default(rf"{classes}\{PROJECT_PROG_ID}\shell\open\command") == self._open_command)

    def set_file_association(self, enabled: bool) -> None:
        classes = self.classes_key
        if enabled:
            _write_default(rf"{classes}\{PROJECT_PROG_ID}", "5graft project")
            _write_default(rf"{classes}\{PROJECT_PROG_ID}\DefaultIcon", f'"{self.executable}",0')
            _write_default(rf"{classes}\{PROJECT_PROG_ID}\shell\open\command", self._open_command)
            _write_default(rf"{classes}\{PROJECT_EXTENSION}", PROJECT_PROG_ID)
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,
                                    rf"{classes}\{PROJECT_EXTENSION}\OpenWithProgids") as key:
                winreg.SetValueEx(key, PROJECT_PROG_ID, 0, winreg.REG_NONE, b"")
        else:
            _delete_tree(rf"{classes}\{PROJECT_PROG_ID}")
            extension = rf"{classes}\{PROJECT_EXTENSION}"
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, extension, 0, winreg.KEY_ALL_ACCESS) as key:
                    if _read_default(extension) == PROJECT_PROG_ID:
                        winreg.DeleteValue(key, "")
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{extension}\OpenWithProgids",
                                    0, winreg.KEY_ALL_ACCESS) as key:
                    winreg.DeleteValue(key, PROJECT_PROG_ID)
            except FileNotFoundError:
                pass
            _delete_if_empty(rf"{extension}\OpenWithProgids")
            _delete_if_empty(extension)
        if classes == CLASSES_KEY:
            _shell32.SHChangeNotify(0x08000000, 0, None, None)  # SHCNE_ASSOCCHANGED: refresh Explorer icons.

    def remove_all(self) -> None:
        """Remove what 5graft created, continuing past any step that fails."""
        for step in (lambda: self.set_shortcut(False), lambda: self.set_file_association(False)):
            try:
                step()
            except OSError:
                pass


UNINSTALL_SHORTCUT = "Uninstall 5graft.lnk"
UNINSTALL_WIZARD_ARGUMENT = "--uninstall-wizard"


def create_uninstall_shortcut(root: Path) -> None:
    """The "Uninstall 5graft" shortcut beside 5graft.exe in the install folder, which opens the wizard.

    Velopack's install and update hooks recreate it; uninstalling deletes it with the folder.
    """
    create_shortcut(root / UNINSTALL_SHORTCUT, root / "current" / "5graft.exe",
                    "Choose how to uninstall 5graft", UNINSTALL_WIZARD_ARGUMENT)


def start_uninstaller(root: Path) -> None:
    """Start the command Installed apps runs, detached so it outlives 5graft.

    It runs outside the install folder so that folder can be deleted.
    """
    subprocess.Popen([str(root / "Update.exe"), "--uninstall"], cwd=str(root.parent), close_fds=True,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)


def other_running_copies(executable: Path) -> int:
    """How many other processes run this executable; Velopack's uninstaller would close them unsaved."""
    if sys.platform != "win32":
        return 0
    ids = (wintypes.DWORD * 4096)()
    needed = wintypes.DWORD()
    if not _kernel32.K32EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(needed)):
        raise ctypes.WinError(ctypes.get_last_error())
    count = 0
    buffer = ctypes.create_unicode_buffer(32768)
    for process_id in ids[:needed.value // ctypes.sizeof(wintypes.DWORD)]:
        if process_id in (0, os.getpid()):
            continue
        handle = _kernel32.OpenProcess(0x1000, False, process_id)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            continue  # Exited, or another user's process.
        try:
            size = wintypes.DWORD(len(buffer))
            if (_kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
                    and _same_path(buffer.value, executable)):
                count += 1
        finally:
            _kernel32.CloseHandle(handle)
    return count


def recycle(paths: list[Path]) -> None:
    """Move files to the Recycle Bin without showing any UI."""
    if not paths:
        return
    operation = _SHFILEOPSTRUCTW()
    operation.wFunc = 3  # FO_DELETE
    operation.pFrom = "".join(f"{Path(path).resolve()}\0" for path in paths) + "\0"
    # FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    operation.fFlags = 0x40 | 0x10 | 0x4 | 0x400
    result = _shell32.SHFileOperationW(ctypes.byref(operation))
    if result or operation.fAnyOperationsAborted:
        raise OSError(f"Moving to the Recycle Bin failed (code {result})")


# What 5graft itself keeps in the data folder; anything else the user put there stays.
SETTINGS_DATA = ("settings.json", "fonts")
LOG_DATA = ("logs",)
USER_DATA = SETTINGS_DATA + LOG_DATA
RECOVERED_PROJECTS = "5graft_recovered_projects"
MOVED_PROJECTS = "5graft_projects"
UNINSTALL_CHOICES = "uninstall-choices.json"
PROJECT_CHOICES = ("keep", "move", "recycle")
# Choices older than this came from a wizard whose uninstall never ran; Installed apps uses the defaults.
CHOICES_LIFETIME = 60 * 60


@dataclass(frozen=True)
class UninstallChoices:
    """What the uninstall wizard was told to do; the defaults are what Installed apps does."""

    projects: str = "keep"  # One of PROJECT_CHOICES.
    keep_settings: bool = False  # settings.json and added fonts.
    keep_logs: bool = False


def save_uninstall_choices(root: Path, choices: UninstallChoices) -> None:
    with atomic_path(root / UNINSTALL_CHOICES) as temporary:
        Path(temporary).write_text(json.dumps({"version": 1, **asdict(choices)}), encoding="utf-8")


def discard_uninstall_choices(root: Path) -> None:
    (root / UNINSTALL_CHOICES).unlink(missing_ok=True)


def load_uninstall_choices(root: Path | None, now: float | None = None) -> UninstallChoices:
    """The wizard's recent choices, or the defaults if there are none or they cannot be read."""
    if root is None:
        return UninstallChoices()
    path = root / UNINSTALL_CHOICES
    try:
        if (now if now is not None else time.time()) - path.stat().st_mtime > CHOICES_LIFETIME:
            return UninstallChoices()
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return UninstallChoices()
    if not (isinstance(data, dict) and data.get("version") == 1 and data.get("projects") in PROJECT_CHOICES
            and isinstance(data.get("keep_settings"), bool) and isinstance(data.get("keep_logs"), bool)):
        return UninstallChoices()
    return UninstallChoices(data["projects"], data["keep_settings"], data["keep_logs"])


def project_files(folder: Path) -> list[Path]:
    """The .5graft projects in a folder and its subfolders."""
    try:
        return sorted(path for path in folder.rglob("*")
                      if path.suffix.lower() == PROJECT_EXTENSION and path.is_file())
    except OSError:
        return []


def _remove_empty_folders(folder: Path) -> None:
    for path in sorted((path for path in folder.rglob("*") if path.is_dir()), reverse=True):
        try:
            path.rmdir()
        except OSError:
            pass
    try:
        folder.rmdir()
    except OSError:
        pass


def handle_projects(choice: str, folder: Path, documents: Path) -> None:
    """Keep, move, or recycle the projects folder's projects; other files there are never deleted."""
    if choice == "move" and folder.is_dir():
        # The whole folder moves, so nothing the user kept beside a project is left behind.
        documents.mkdir(parents=True, exist_ok=True)
        shutil.move(folder, _unused_path(documents / MOVED_PROJECTS))
    elif choice == "recycle":
        recycle(project_files(folder))
        _remove_empty_folders(folder)


def remove_user_data(data: Path, *, settings: bool = True, logs: bool = True) -> None:
    """Delete 5graft's own settings and added fonts, and its logs, then the folder if nothing else is left."""
    names = (SETTINGS_DATA if settings else ()) + (LOG_DATA if logs else ())
    for name in names:
        path = data / name
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    if settings:
        for leftover in data.glob(".settings-*.json"):  # An interrupted atomic save.
            leftover.unlink(missing_ok=True)
    try:
        data.rmdir()
    except OSError:
        pass  # Missing, or still holds the user's own files.


def _unused_path(path: Path) -> Path:
    number = 2
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({number}){path.suffix}")
        number += 1
    return candidate


def rescue_projects(root: Path, destination: Path) -> list[Path]:
    """Move .5graft projects out of the install folder, which Velopack deletes whole."""
    moved = []
    for project in sorted(root.rglob("*")):
        if project.suffix.lower() != PROJECT_EXTENSION or not project.is_file():
            continue
        try:
            destination.mkdir(parents=True, exist_ok=True)
            target = _unused_path(destination / project.name)
            shutil.move(project, target)
        except OSError:
            continue
        moved.append(target)
    return moved


def remove_installed_data(integration: DesktopIntegration | None = None, data: Path | None = None,
                          root: Path | None = None, documents: Path | None = None) -> None:
    """Velopack's before-uninstall hook: undo what 5graft created, as the uninstall wizard was told.

    Each step runs even if an earlier one fails, because the hook cannot report errors; a step
    that fails leaves the user's files where they were.
    """
    steps = []
    integration = integration or DesktopIntegration.for_this_copy()
    if integration is not None:
        steps.append(integration.remove_all)
    root = root or install_root()
    data = data or data_directory()
    choices = load_uninstall_choices(root)

    def documents_path() -> Path:
        return documents or documents_folder()

    if root is not None:
        steps.append(lambda: rescue_projects(root, documents_path() / RECOVERED_PROJECTS))
    if choices.projects != "keep":
        steps.append(lambda: handle_projects(choices.projects, data / "projects", documents_path()))
    steps.append(lambda: remove_user_data(data, settings=not choices.keep_settings, logs=not choices.keep_logs))
    for step in steps:
        try:
            step()
        except OSError:
            pass
