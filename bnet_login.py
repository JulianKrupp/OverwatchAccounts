"""
Battle.net Account-Wechsel per Windows-UI-Automation (UIA, via pywinauto).

Battle.net (Chromium/CEF) legt seine Bedienelemente ueber UIA offen. Statt fester
Klick-Koordinaten werden Buttons/Felder deshalb ueber ihren NAMEN gefunden - das
ist unabhaengig von Fensterposition, Groesse und DPI.

Ablauf beim Wechsel:
  1. Laeuft Battle.net? Sonst 'Battle.net Launcher.exe' starten und warten.
  2. Eingeloggt? -> Kontomenue oben rechts oeffnen -> 'Ausloggen'.
  3. Login-Screen: ggf. 'Account wechseln' -> E-Mail -> 'Fortfahren'
     -> Passwort -> 'Einloggen'.
  4. Warten, bis der Client wieder eingeloggt ist.

Passwoerter liegen verschluesselt im Windows-Anmeldeinformationsspeicher (keyring),
gemeinsam mit bnet_auto.py (gleicher Service-Name und gleiche Accountliste).

Einrichtung:
  pip install pywinauto keyring pyperclip customtkinter
Nutzung:
  python bnet_gui.py                   # Oberflaeche (oder BnetSwitcher.bat)
  python bnet_login.py add <email>     # Passwort abfragen + speichern
  python bnet_login.py switch <email>  # ausloggen + Ziel-Account einloggen
  python bnet_login.py status          # Zustand des Clients anzeigen
  python bnet_login.py dump            # alle bedienbaren Elemente auflisten (Diagnose)
"""
from __future__ import annotations
import argparse, getpass, re, subprocess, sys, time
from typing import Callable

from bnet_auto import SERVICE, LAUNCHER_CANDIDATES, ConfigError, load_config, save_config
from bnet_shell import process_ids

# Namen der Elemente (Regex, Gross/Klein egal). Deutsch + Englisch als Rueckfall.
NAMES = {
    "logout":         r"^(Ausloggen|Abmelden|Log ?out)$",
    "switch_account": r"^(Account wechseln|Anderen Account verwenden|Switch Account|Use a different account)$",
    "continue":       r"^(Fortfahren|Weiter|Continue)$",
    "login":          r"^(Einloggen|Anmelden|Log ?in)$",
    "email":          r"(E-?Mail|Telefon|Phone|Battle\.?net)",
    "expired":        r"(Sitzung ist abgelaufen|session (has )?expired)",
}
LOGIN_ATTEMPTS = 3
CLICKABLE = ("Button", "Hyperlink", "MenuItem", "Text", "ListItem")
GAME_PROCESSES = ["Overwatch.exe"]
WAIT_LAUNCH, WAIT_STATE, POLL = 60.0, 25.0, 0.2
WAIT_MANUAL = 300.0  # Zeit fuer die eigene Passworteingabe

Log = Callable[[str], None]


class BnetError(RuntimeError):
    pass


# --- Prozesse ---------------------------------------------------------------
def bnet_pids() -> set[int]:
    return process_ids("Battle.net.exe")


def game_running() -> str | None:
    return next((g for g in GAME_PROCESSES if process_ids(g)), None)


# --- UIA-Helfer -------------------------------------------------------------
# Direkte (native) UIA-Abfragen: eine FindAll-Abfrage pro Fenster mit gecachten
# Eigenschaften statt pywinauto.descendants() - ~100x schneller.
_IUIA = None
_CACHED = ("Name", "AutomationId", "ControlType", "BoundingRectangle", "IsPassword", "IsOffscreen")


def _uia():
    global _IUIA
    if _IUIA is None:
        from pywinauto.uia_defines import IUIA
        _IUIA = IUIA()
    return _IUIA


def _prop(name: str) -> int:
    return getattr(_uia().UIA_dll, f"UIA_{name}PropertyId")


def _any_of(prop: str, values):
    ia = _uia()
    conds = [ia.iuia.CreatePropertyCondition(_prop(prop), v) for v in values]
    cond = conds[0]
    for c in conds[1:]:
        cond = ia.iuia.CreateOrCondition(cond, c)
    return cond


def _wrap(el):
    from pywinauto.controls.uiawrapper import UIAWrapper
    from pywinauto.uia_element_info import UIAElementInfo
    return UIAWrapper(UIAElementInfo(el))


def _hwnds(pids: set[int]) -> list[int]:
    """Sichtbare Top-Level-Fenster der Prozesse (Win32, deutlich schneller als UIA)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    out = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids:
                r = wintypes.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(r))
                if r.right - r.left > 200:
                    out.append(hwnd)
        return True

    user32.EnumWindows(cb, 0)
    return out


def _roots() -> list:
    ia = _uia()
    roots = []
    for hwnd in _hwnds(bnet_pids()):
        try:
            roots.append(ia.iuia.ElementFromHandle(hwnd))
        except Exception:  # noqa
            continue
    return roots


def _by_id(auto_id: str):
    """Element per AutomationId (natives FindFirst, ~10 ms) als (fenster, element) roh."""
    ia = _uia()
    cond = ia.iuia.CreatePropertyCondition(_prop("AutomationId"), auto_id)
    for root in _roots():
        try:
            el = root.FindFirst(ia.tree_scope["descendants"], cond)
        except Exception:  # noqa
            continue
        if el:
            return root, el
    return None


def bnet_windows():
    return [_wrap(r) for r in _roots()]


def _scan(types=CLICKABLE):
    """Sichtbare Elemente der Typen als (fenster, element, typ, name, auto_id, ist_passwort)."""
    ia = _uia()
    type_ids = {ia.known_control_types[t]: t for t in types}
    cache = ia.iuia.CreateCacheRequest()
    for p in _CACHED:
        cache.AddProperty(_prop(p))
    cond = _any_of("ControlType", list(type_ids))
    for root in _roots():
        try:
            arr = root.FindAllBuildCache(ia.tree_scope["descendants"], cond, cache)
        except Exception:  # noqa (Fenster gerade verschwunden)
            continue
        for i in range(arr.Length):
            el = arr.GetElement(i)
            r = el.CachedBoundingRectangle
            if el.CachedIsOffscreen or r.right <= r.left or r.bottom <= r.top:
                continue
            yield (root, el, type_ids.get(el.CachedControlType, "?"), (el.CachedName or "").strip(),
                   el.CachedAutomationId or "", bool(el.CachedIsPassword))


def find(pattern: str, types=CLICKABLE, timeout: float = 0.0):
    """Erstes sichtbares Element, dessen Name auf `pattern` passt (oder None)."""
    rx = re.compile(pattern, re.I)
    end = time.time() + timeout
    while True:
        for root, el, _t, name, _a, _p in _scan(types):
            if rx.search(name):
                return _wrap(root), _wrap(el)
        if time.time() >= end:
            return None
        time.sleep(POLL)


def account_menu():
    """Kontomenue oben rechts (MenuItem 'BattleTag, Online, ...')."""
    # Schnellweg: liegt direkt hinter der Benachrichtigungs-Gruppe.
    pill = _by_id("notification-pill")
    if pill:
        root, el = pill
        walker = _uia().iuia.ControlViewWalker
        try:
            sib = walker.GetNextSiblingElement(walker.GetParentElement(el))
            for _ in range(5):
                if not sib:
                    break
                if (sib.CurrentAutomationId or "").startswith("DropdownMenu_") and "," in (sib.CurrentName or ""):
                    return _wrap(root), _wrap(sib)
                sib = walker.GetNextSiblingElement(sib)
        except Exception:  # noqa
            pass
    for root, el, _t, name, aid, _p in _scan(("MenuItem",)):
        if aid.startswith("DropdownMenu_") and "," in name:
            return _wrap(root), _wrap(el)
    return None


def edits():
    """Sichtbare Eingabefelder als (fenster, element, ist_passwort)."""
    return [(_wrap(root), _wrap(el), pw) for root, el, _t, _n, _a, pw in _scan(("Edit",))]


def click(hit) -> None:
    w, el = hit
    try:
        w.set_focus()
    except Exception:  # noqa
        pass
    for method in ("invoke", "expand", "click_input"):
        try:
            getattr(el, method)()
            return
        except Exception:  # noqa
            continue
    raise BnetError(f"Konnte '{el.element_info.name}' nicht anklicken.")


def _clipboard_text() -> str | None:
    import win32clipboard as cb
    try:
        cb.OpenClipboard()
        try:
            return cb.GetClipboardData(cb.CF_UNICODETEXT)
        finally:
            cb.CloseClipboard()
    except Exception:  # noqa (leer oder kein Text)
        return None


def _clipboard_set(text: str, private: bool = True) -> None:
    """Text in die Zwischenablage. `private` markiert ihn so, dass Windows ihn
    nicht in den Verlauf (Win+V) uebernimmt und nicht in die Cloud synchronisiert
    - dieselben Formate setzen Passwortmanager."""
    import struct
    import win32clipboard as cb
    for _ in range(10):  # Zwischenablage kann kurz von anderen Programmen belegt sein
        try:
            cb.OpenClipboard()
            break
        except Exception:  # noqa
            time.sleep(0.05)
    else:
        raise BnetError("Zwischenablage ist belegt.")
    try:
        cb.EmptyClipboard()
        cb.SetClipboardData(cb.CF_UNICODETEXT, text)
        if private:
            off = struct.pack("<I", 0)
            cb.SetClipboardData(cb.RegisterClipboardFormat("ExcludeClipboardContentFromMonitorProcessing"), b"\0")
            cb.SetClipboardData(cb.RegisterClipboardFormat("CanIncludeInClipboardHistory"), off)
            cb.SetClipboardData(cb.RegisterClipboardFormat("CanUploadToCloudClipboard"), off)
    finally:
        cb.CloseClipboard()


def _bnet_has_focus() -> bool:
    """True, wenn das Vordergrundfenster UND das fokussierte UIA-Element zu
    Battle.net gehoeren - sonst landen Strg+A/Strg+V in einem fremden Fenster."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    pids = bnet_pids()
    hwnd = user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not hwnd or pid.value not in pids:
        return False
    try:
        return _uia().iuia.GetFocusedElement().CurrentProcessId in pids
    except Exception:  # noqa
        return False


def _focus(w, el) -> None:
    """Battle.net + Feld fokussieren; bricht ab, wenn das nicht gelingt."""
    for _ in range(3):
        try:
            w.set_focus()
        except Exception:  # noqa
            pass
        try:
            el.set_focus()
        except Exception:  # noqa
            el.click_input()
        time.sleep(0.1)
        if _bnet_has_focus():
            return
    raise BnetError("Battle.net hat keinen Tastaturfokus - Eingabe abgebrochen (nichts eingefuegt).")


def type_into(w, el, text: str) -> None:
    """Text per Zwischenablage einfuegen (layoutunabhaengig, auch Sonderzeichen).
    Der Text wird vom Zwischenablage-Verlauf ausgeschlossen, danach wird der
    vorherige Inhalt wiederhergestellt. Eingefuegt wird nur, wenn Battle.net den
    Fokus hat."""
    from pywinauto.keyboard import send_keys
    previous = _clipboard_text()
    _focus(w, el)
    try:
        _clipboard_set(text)
        time.sleep(0.15)
        if not _bnet_has_focus():  # Fokus kann sich in der Zwischenzeit geaendert haben
            raise BnetError("Fokus hat Battle.net verlassen - Eingabe abgebrochen (nichts eingefuegt).")
        send_keys("^a^v", pause=0.05)
        time.sleep(0.2)
    finally:
        _clipboard_set(previous or "", private=not previous)


# --- Zustand ----------------------------------------------------------------
def state() -> str:
    """'not_running' | 'hidden' (nur im Tray) | 'starting' | 'home' | 'login'"""
    if not bnet_pids():
        return "not_running"
    if not _roots():
        return "hidden"
    if _by_id("notification-pill") and account_menu():
        return "home"
    if _by_id("accountName") or _by_id("password") or edits() or find(NAMES["switch_account"]):
        return "login"
    return "starting"


def current_account() -> str | None:
    hit = account_menu()
    return hit[1].element_info.name.split(",")[0].strip() if hit else None


def wait_state(wanted: set[str], timeout: float) -> str:
    end = time.time() + timeout
    s = state()
    while s not in wanted and time.time() < end:
        time.sleep(POLL)
        s = state()
    return s


# --- Schritte ---------------------------------------------------------------
def ensure_running(log: Log) -> str:
    s = state()
    if s in ("not_running", "hidden"):
        # Der Launcher startet Battle.net bzw. holt ein Tray-Fenster in den Vordergrund.
        launcher = next((p for p in LAUNCHER_CANDIDATES if p.exists()), None)
        if not launcher:
            raise BnetError("Battle.net Launcher.exe nicht gefunden.")
        log("Starte Battle.net ..." if s == "not_running" else "Hole Battle.net in den Vordergrund ...")
        subprocess.Popen([str(launcher)])
    if s not in ("home", "login"):
        log("Warte auf Battle.net-Fenster ...")
        s = wait_state({"home", "login"}, WAIT_LAUNCH)
        if s not in ("home", "login"):
            raise BnetError("Battle.net-Fenster ist nicht rechtzeitig erschienen.")
    return s


def logout(log: Log) -> None:
    menu = account_menu()
    if not menu:
        raise BnetError("Kontomenue nicht gefunden.")
    log(f"Logge {current_account()} aus ...")
    click(menu)
    item = find(NAMES["logout"], timeout=5)
    if not item:
        raise BnetError("Menuepunkt 'Ausloggen' nicht gefunden (Diagnose: `dump` bei offenem Menue).")
    click(item)
    if wait_state({"login"}, WAIT_STATE) != "login":
        raise BnetError("Login-Screen ist nach dem Ausloggen nicht erschienen.")


class SessionExpired(BnetError):
    pass


def _expired() -> bool:
    return find(NAMES["expired"], types=("Text",)) is not None


def _wait_or_expire(cond: Callable, timeout: float):
    """Wartet, bis cond() etwas liefert. Erscheint stattdessen 'Sitzung ist
    abgelaufen' (frisches E-Mail-Formular), wird SessionExpired geworfen."""
    start = time.time()
    while time.time() < start + timeout:
        result = cond()
        if result:
            return result
        # kurz Zeit lassen: die alte Meldung kann noch vom letzten Versuch stehen
        if time.time() > start + 2 and _expired():
            raise SessionExpired("Sitzung abgelaufen.")
        time.sleep(POLL)
    return None


def login(email: str, password: str | None, log: Log) -> None:
    """Ohne `password` wird nur bis zum Passwortfeld automatisiert; danach
    gibt der Nutzer das Passwort selbst ein."""
    for attempt in range(1, LOGIN_ATTEMPTS + 1):
        try:
            _login_once(email, password, log)
            return
        except SessionExpired:
            if attempt == LOGIN_ATTEMPTS:
                raise BnetError(f"Sitzung {LOGIN_ATTEMPTS}x abgelaufen - Battle.net neu starten.")
            log(f"'Sitzung abgelaufen' - neuer Versuch ({attempt + 1}/{LOGIN_ATTEMPTS}) ...")


def _login_once(email: str, password: str | None, log: Log) -> None:
    # Gespeicherter Account vorausgewaehlt ('Willkommen zurueck')? -> erst wechseln.
    end = time.time() + WAIT_STATE
    while not edits() and time.time() < end:
        time.sleep(POLL)
    plain = [e for e in edits() if not e[2]]
    if not plain:
        sw = find(NAMES["switch_account"])
        if sw:
            log("Klicke 'Account wechseln' ...")
            click(sw)
        end = time.time() + WAIT_STATE
        while not plain and time.time() < end:
            time.sleep(POLL)
            plain = [e for e in edits() if not e[2]]
    if not plain:
        raise BnetError("E-Mail-Feld nicht gefunden.")
    named = [e for e in plain if re.search(NAMES["email"], e[1].element_info.name or "", re.I)]
    w, el, _ = (named or plain)[0]
    log(f"E-Mail eingeben: {email}")
    type_into(w, el, email)

    pw_field = next((e for e in edits() if e[2]), None)
    if not pw_field:  # zweistufiger Login: erst 'Fortfahren'
        cont = find(NAMES["continue"], types=("Button",), timeout=3)
        if not cont:
            raise BnetError("Button 'Fortfahren' nicht gefunden.")
        click(cont)
        pw_field = _wait_or_expire(lambda: next((e for e in edits() if e[2]), None), WAIT_STATE)
    if not pw_field:
        raise BnetError("Passwort-Feld nicht gefunden.")
    if password is None:
        _await_manual_password(*pw_field[:2], log)
        return
    log("Passwort eingeben ...")
    type_into(pw_field[0], pw_field[1], password)

    btn = find(NAMES["login"], types=("Button",), timeout=3)
    if not btn:
        raise BnetError("Button 'Einloggen' nicht gefunden.")
    click(btn)
    log("Warte auf Anmeldung ...")
    if not _wait_or_expire(lambda: state() == "home", WAIT_LAUNCH):
        raise BnetError("Nicht eingeloggt - evtl. Authenticator-Abfrage, Captcha oder falsches Passwort.")
    log(f"Eingeloggt als {current_account()}.")


def _await_manual_password(w, el, log: Log) -> None:
    """Passwortfeld fokussieren und warten, bis der Nutzer selbst einloggt."""
    try:
        w.set_focus()
        el.set_focus()
    except Exception:  # noqa
        pass
    log("Bitte jetzt das Passwort in Battle.net eingeben und einloggen ...")
    end = time.time() + WAIT_MANUAL
    while time.time() < end:
        if state() == "home":
            log(f"Eingeloggt als {current_account()}.")
            return
        time.sleep(1.0)
    raise BnetError("Login wurde nicht abgeschlossen (Zeit abgelaufen).")


def has_password(email: str) -> bool:
    import keyring
    return keyring.get_password(SERVICE, email.strip().lower()) is not None


def switch(email: str, log: Log = print, force: bool = False) -> str | None:
    """Wechselt zu `email`; liefert den BattleTag des neuen Accounts."""
    import keyring
    email = email.strip().lower()
    password = keyring.get_password(SERVICE, email)  # None = Passwort selbst eingeben
    game = game_running()
    if game and not force:
        raise BnetError(f"{game} laeuft noch - erst das Spiel beenden.")
    if ensure_running(log) == "home":
        logout(log)
    login(email, password, log)
    return current_account()


# --- Accountverwaltung ------------------------------------------------------
def save_account(email: str, password: str | None) -> None:
    """Account speichern. `password=None`: Passwort nicht sichern (ein bereits
    gespeichertes wird geloescht) - beim Wechsel gibt man es dann selbst ein."""
    import keyring
    email = email.strip().lower()
    if password:
        keyring.set_password(SERVICE, email, password)
    else:
        try:
            keyring.delete_password(SERVICE, email)
        except Exception:  # noqa (war nicht gespeichert)
            pass
    cfg = load_config()
    if email not in cfg["accounts"]:
        cfg["accounts"].append(email)
        save_config(cfg)


def delete_account(email: str) -> None:
    import keyring
    try:
        keyring.delete_password(SERVICE, email)
    except Exception:  # noqa
        pass
    cfg = load_config()
    cfg["accounts"] = [a for a in cfg["accounts"] if a != email]
    save_config(cfg)


def rename_account(old: str, new: str) -> None:
    """E-Mail eines Accounts aendern: Passwort, Listenposition, BattleTag und
    Raenge-Zuordnung wandern mit."""
    import keyring
    old, new = old.strip().lower(), new.strip().lower()
    if old == new:
        return
    cfg = load_config()
    if new in cfg["accounts"]:
        raise BnetError(f"{new} ist bereits gespeichert.")
    password = keyring.get_password(SERVICE, old)
    if password:
        keyring.set_password(SERVICE, new, password)  # erst neu anlegen, dann alt loeschen
        keyring.delete_password(SERVICE, old)
    cfg["accounts"] = [new if a == old else a for a in cfg["accounts"]]
    for key in ("tags", "battletags"):
        if old in cfg.get(key, {}):
            cfg[key][new] = cfg[key].pop(old)
    save_config(cfg)


def dump() -> None:
    for _r, _e, ctype, name, aid, _p in _scan(CLICKABLE + ("Edit", "CheckBox")):
        print(f"{ctype:9} {name!r:60} id={aid!r}")


def main(argv=None) -> int:
    if sys.stdout:  # unter pythonw.exe gibt es kein stdout
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="Battle.net Account-Wechsel (UI-Automation)")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("gui")
    a = sub.add_parser("add"); a.add_argument("email")
    r = sub.add_parser("remove"); r.add_argument("email")
    sub.add_parser("list")
    sub.add_parser("status")
    sub.add_parser("dump")
    s = sub.add_parser("switch"); s.add_argument("email")
    s.add_argument("--force", action="store_true", help="auch wenn ein Spiel laeuft")
    args = p.parse_args(argv)
    try:
        if args.cmd in (None, "gui"):
            import bnet_gui
            bnet_gui.main()
        elif args.cmd == "add":
            pw = getpass.getpass(f"Passwort fuer {args.email} (unsichtbar, leer = nicht speichern): ")
            save_account(args.email, pw or None)
            print("Gespeichert." if pw else "Gespeichert ohne Passwort - beim Wechsel selbst eingeben.")
        elif args.cmd == "remove":
            delete_account(args.email.strip().lower())
        elif args.cmd == "list":
            for acc in load_config()["accounts"]:
                print(acc)
        elif args.cmd == "status":
            print(state(), current_account() or "")
        elif args.cmd == "dump":
            dump()
        elif args.cmd == "switch":
            switch(args.email, force=args.force)
    except (BnetError, ConfigError) as e:
        print(f"FEHLER: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
