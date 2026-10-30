"""
Battle.net Account-Switcher per UI-Automatisierung.

Statt Dateien zu tauschen, bedient dieses Skript den Battle.net-Client wie ein
Mensch: Avatar -> Ausloggen -> Account wechseln -> E-Mail eingeben -> Fortfahren
-> Passwort eingeben -> Einloggen ("Eingeloggt bleiben" ist standardmaessig an).

Passwoerter werden im Windows-Anmeldeinformationsspeicher abgelegt (via keyring),
niemals im Klartext auf der Platte. Eingegeben werden E-Mail/Passwort per
Zwischenablage (Strg+V) - das ist unabhaengig vom Tastaturlayout und damit
zuverlaessig auch bei Sonderzeichen.

Einmalige Einrichtung:
  pip install pyautogui pyperclip keyring pygetwindow
  python bnet_auto.py add   deine-email@x.de        # fragt Passwort ab, speichert verschluesselt
  python bnet_auto.py calibrate                      # Klickpunkte deines Clients lernen

Nutzung:
  python bnet_auto.py switch deine-email@x.de        # aus Home-Screen ausloggen + Zielaccount einloggen
  python bnet_auto.py switch deine-email@x.de --state login   # wenn schon der Login-Screen offen ist
  python bnet_auto.py list

Hinweis: Kalibriere mit Battle.net an seiner ueblichen Fenster-Position. Wird das
Fenster verschoben, ggf. neu kalibrieren. Best-Effort-Automatik ohne Garantie.
"""
from __future__ import annotations
import argparse, getpass, json, os, subprocess, sys, time
from pathlib import Path

SERVICE = "bnet_auto"
CONFIG = Path(__file__).resolve().parent / "bnet_auto_config.json"
LAUNCHER_CANDIDATES = [
    Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Battle.net" / "Battle.net Launcher.exe",
    Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Battle.net" / "Battle.net Launcher.exe",
]
# Reihenfolge der zu kalibrierenden Klickpunkte (mit Erklaerung fuer den Nutzer).
POINTS = [
    ("avatar",          "Avatar/Name OBEN RECHTS im eingeloggten Battle.net (oeffnet das Kontomenue)"),
    ("ausloggen",       "Menuepunkt 'Ausloggen' (Kontomenue oeffnen, dann Maus darueber)"),
    ("account_wechseln","Link 'Account wechseln' auf dem 'Willkommen zurueck'-Login-Screen"),
    ("email_field",     "E-Mail-Eingabefeld auf dem 'Anmelden oder registrieren'-Screen"),
    ("fortfahren",      "Button 'Fortfahren'"),
    ("passwort_field",  "Passwort-Eingabefeld auf dem 'Willkommen zurueck'-Screen"),
    ("einloggen",       "Button 'Einloggen'"),
]
DEFAULT_WAITS = {"launch": 8.0, "after_logout": 3.5, "after_continue": 3.0, "step": 1.0}


# --- Konfiguration (Klickpunkte + Accountliste) ---
class ConfigError(RuntimeError):
    pass


def load_config() -> dict:
    """Unlesbare Config -> ConfigError statt leerer Config: sonst wuerde der
    naechste save_config() alle Accounts ueberschreiben."""
    cfg = {"points": {}, "accounts": [], "waits": dict(DEFAULT_WAITS)}
    if CONFIG.exists():
        try:
            data = json.loads(CONFIG.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise ConfigError(f"{CONFIG.name} ist beschaedigt ({e}). Datei pruefen oder umbenennen.") from e
        if not isinstance(data, dict) or not isinstance(data.get("accounts", []), list):
            raise ConfigError(f"{CONFIG.name} hat ein unerwartetes Format. Datei pruefen oder umbenennen.")
        cfg.update(data)
    return cfg


def save_config(cfg: dict) -> None:
    """Atomar schreiben: erst Temp-Datei, dann ersetzen - ein Absturz mitten im
    Schreiben hinterlaesst nie eine halbe Datei."""
    tmp = CONFIG.with_name(CONFIG.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(5):  # Virenscanner/Indexer koennen die Datei kurz sperren
        try:
            os.replace(tmp, CONFIG)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.1)


# --- Passwoerter (Windows Credential Manager via keyring) ---
def _keyring():
    import keyring
    return keyring


def add_account(email: str) -> int:
    email = email.strip().lower()
    pw = getpass.getpass(f"Passwort fuer {email} (Eingabe unsichtbar): ")
    if not pw:
        print("Kein Passwort eingegeben - abgebrochen.")
        return 1
    _keyring().set_password(SERVICE, email, pw)
    cfg = load_config()
    if email not in cfg["accounts"]:
        cfg["accounts"].append(email)
    save_config(cfg)
    print(f"Gespeichert (verschluesselt): {email}")
    return 0


def remove_account(email: str) -> int:
    email = email.strip().lower()
    try:
        _keyring().delete_password(SERVICE, email)
    except Exception:  # noqa
        pass
    cfg = load_config()
    cfg["accounts"] = [a for a in cfg["accounts"] if a != email]
    save_config(cfg)
    print(f"Entfernt: {email}")
    return 0


def list_accounts() -> int:
    cfg = load_config()
    if not cfg["accounts"]:
        print("Keine Accounts gespeichert. Zuerst: python bnet_auto.py add <email>")
        return 0
    calibrated = "ja" if cfg.get("points") else "NEIN - erst `calibrate`!"
    print(f"Kalibriert: {calibrated}\nGespeicherte Accounts:")
    for a in cfg["accounts"]:
        print(f"  - {a}")
    return 0


# --- Fenster-Handling ---
def focus_bnet(waits: dict) -> None:
    import pygetwindow as gw
    for w in gw.getWindowsWithTitle("Battle.net"):
        try:
            if w.width < 200:  # Explorer-Fenster desselben Titels grob aussortieren
                continue
            w.activate()
            return
        except Exception:  # noqa
            continue
    for launcher in LAUNCHER_CANDIDATES:
        if launcher.exists():
            subprocess.Popen([str(launcher)])
            time.sleep(waits["launch"])
            return
    print("WARN: Battle.net-Fenster nicht gefunden - bitte manuell in den Vordergrund holen.")


# --- Eingabe-Helfer (layout-unabhaengig via Zwischenablage) ---
def _click(pt) -> None:
    import pyautogui
    pyautogui.click(pt[0], pt[1])


def _paste(text: str) -> None:
    """Einfuegen per Zwischenablage - als privat markiert (kein Win+V-Verlauf,
    keine Cloud-Synchronisierung) und danach sofort wieder geleert."""
    import pyautogui
    from bnet_login import _clipboard_set
    _clipboard_set(text)
    try:
        time.sleep(0.15)
        pyautogui.hotkey("ctrl", "a")
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.15)
    finally:
        _clear_clipboard()


def _clear_clipboard() -> None:
    from bnet_login import _clipboard_set
    try:
        _clipboard_set("")
    except Exception:  # noqa
        pass


# --- Kalibrierung ---
def calibrate() -> int:
    import pyautogui  # noqa (frueh pruefen, ob installiert)
    cfg = load_config()
    pts = {}
    print("Kalibrierung: Battle.net so vorbereiten wie beschrieben, Maus JEWEILS ueber das")
    print("genannte Element bewegen und Enter druecken (nicht klicken).\n")
    for name, desc in POINTS:
        input(f"[{name}] {desc}\n  -> Maus positionieren, dann Enter...")
        x, y = pyautogui.position()
        pts[name] = [int(x), int(y)]
        print(f"  gespeichert: {x},{y}\n")
    cfg["points"] = pts
    cfg.setdefault("waits", dict(DEFAULT_WAITS))
    save_config(cfg)
    print("Kalibrierung gespeichert.")
    return 0


# --- Wechsel ---
def switch(email: str, state: str) -> int:
    email = email.strip().lower()
    pw = _keyring().get_password(SERVICE, email)
    if not pw:
        print(f"Kein Passwort fuer {email}. Zuerst: python bnet_auto.py add {email}")
        return 1
    cfg = load_config()
    pts = cfg.get("points") or {}
    missing = [n for n, _ in POINTS if n not in pts]
    if missing:
        print(f"Nicht kalibriert ({', '.join(missing)}). Zuerst: python bnet_auto.py calibrate")
        return 1
    w = {**DEFAULT_WAITS, **cfg.get("waits", {})}
    try:
        import pyautogui  # noqa
    except ImportError:
        print("pyautogui/pyperclip/pygetwindow fehlen. Installiere: pip install pyautogui pyperclip keyring pygetwindow")
        return 1

    focus_bnet(w)
    time.sleep(w["step"])
    if state == "home":
        _click(pts["avatar"]); time.sleep(w["step"])
        _click(pts["ausloggen"]); time.sleep(w["after_logout"])
    _click(pts["account_wechseln"]); time.sleep(w["step"])
    _click(pts["email_field"]); time.sleep(0.2)
    _paste(email)
    _click(pts["fortfahren"]); time.sleep(w["after_continue"])
    _click(pts["passwort_field"]); time.sleep(0.2)
    _paste(pw)
    _click(pts["einloggen"])
    _clear_clipboard()
    print(f"Wechsel zu {email} ausgeloest.")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Battle.net Account-Switcher (UI-Automatisierung)")
    sub = p.add_subparsers(dest="cmd")
    a = sub.add_parser("add"); a.add_argument("email")
    r = sub.add_parser("remove"); r.add_argument("email")
    sub.add_parser("list")
    sub.add_parser("calibrate")
    s = sub.add_parser("switch"); s.add_argument("email")
    s.add_argument("--state", choices=["home", "login"], default="home",
                   help="home = aus eingeloggtem Client; login = Login-Screen ist schon offen")
    args = p.parse_args(argv)
    if args.cmd == "add":
        return add_account(args.email)
    if args.cmd == "remove":
        return remove_account(args.email)
    if args.cmd == "list":
        return list_accounts()
    if args.cmd == "calibrate":
        return calibrate()
    if args.cmd == "switch":
        return switch(args.email, args.state)
    p.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
