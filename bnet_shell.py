"""
Windows-Integration: Taskleiste, Startmenue, Autostart, Start mit Battle.net.

- Eigene AppUserModelID + Icon, damit das Fenster in der Taskleiste als eigene
  App erscheint (nicht als "Python") und angeheftet werden kann.
- Startmenue-Verknuepfung mit derselben AppUserModelID (Voraussetzung fuers
  Anheften). Windows erlaubt kein programmatisches Anheften - das macht der
  Nutzer per Rechtsklick -> "An Taskleiste anheften".
- Autostart / Start mit Battle.net = Verknuepfungen im Autostart-Ordner des
  Nutzers. Die Watch-Variante startet einen unsichtbaren Waechter, der die
  Oberflaeche oeffnet, sobald Battle.net.exe startet.
"""
from __future__ import annotations
import ctypes, os, subprocess, sys, time
from ctypes import wintypes
from pathlib import Path

APP_ID = "Julian.BnetAccountSwitcher"
APP_NAME = "Battle.net Account-Wechsel"
HERE = Path(__file__).resolve().parent
ICON = HERE / "bnet_switcher.ico"
GUI_SCRIPT = HERE / "bnet_gui.py"
PYTHONW = Path(sys.executable).with_name("pythonw.exe")

_PROGRAMS = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
START_MENU_LNK = _PROGRAMS / f"{APP_NAME}.lnk"
AUTOSTART_LNK = _PROGRAMS / "Startup" / f"{APP_NAME}.lnk"
WATCH_LNK = _PROGRAMS / "Startup" / f"{APP_NAME} (mit Battle.net).lnk"
WATCH_INTERVAL = 3.0
GUI_MUTEX = "Local\\BnetAccountSwitcherGUI"
WATCH_MUTEX = "Local\\BnetAccountSwitcherWatch"


# --- Prozesse (Toolhelp-Snapshot, ohne tasklist-Aufruf) ---------------------
class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


def process_ids(image: str) -> set[int]:
    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    entry = _PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    pids = set()
    try:
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == image.lower():
                pids.add(entry.th32ProcessID)
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return pids


# --- Taskleiste / Einzelinstanz ----------------------------------------------
def set_app_id() -> None:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)


def single_instance(name: str = GUI_MUTEX) -> bool:
    """True, wenn dies die erste Instanz ist (Mutex bleibt bis Prozessende)."""
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = wintypes.HANDLE
    single_instance._handles = getattr(single_instance, "_handles", [])
    single_instance._handles.append(k32.CreateMutexW(None, False, name))
    return k32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def bring_existing_to_front() -> None:
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, APP_NAME)
    if hwnd:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)


# --- Verknuepfungen ------------------------------------------------------------
def _create_shortcut(path: Path, args: str) -> None:
    import pythoncom
    from win32com.shell import shell
    from win32com.propsys import propsys, pscon
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                      shell.IID_IShellLink)
    link.SetPath(str(PYTHONW))
    link.SetArguments(f'"{GUI_SCRIPT}" {args}'.strip())
    link.SetWorkingDirectory(str(HERE))
    link.SetIconLocation(str(ICON), 0)
    link.SetDescription(APP_NAME)
    store = link.QueryInterface(propsys.IID_IPropertyStore)
    store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID))
    store.Commit()
    path.parent.mkdir(parents=True, exist_ok=True)
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(path), 0)


def ensure_start_menu_shortcut() -> None:
    if not START_MENU_LNK.exists():
        _create_shortcut(START_MENU_LNK, "")


def autostart_enabled() -> bool:
    return AUTOSTART_LNK.exists()


def set_autostart(on: bool) -> None:
    if on:
        _create_shortcut(AUTOSTART_LNK, "--minimized")
    else:
        AUTOSTART_LNK.unlink(missing_ok=True)


def watch_enabled() -> bool:
    return WATCH_LNK.exists()


def set_watch(on: bool) -> None:
    if on:
        _create_shortcut(WATCH_LNK, "--watch")
        subprocess.Popen([str(PYTHONW), str(GUI_SCRIPT), "--watch"], cwd=str(HERE))
    else:
        WATCH_LNK.unlink(missing_ok=True)  # laufender Waechter beendet sich selbst


# --- Waechter ------------------------------------------------------------------
def watch() -> None:
    """Oeffnet die Oberflaeche, sobald Battle.net startet. Endet, wenn die
    Option abgeschaltet (Verknuepfung entfernt) wird."""
    if not single_instance(WATCH_MUTEX):
        return
    was_running = bool(process_ids("Battle.net.exe"))
    while watch_enabled():
        running = bool(process_ids("Battle.net.exe"))
        if running and not was_running:
            subprocess.Popen([str(PYTHONW), str(GUI_SCRIPT)], cwd=str(HERE))
        was_running = running
        time.sleep(WATCH_INTERVAL)
