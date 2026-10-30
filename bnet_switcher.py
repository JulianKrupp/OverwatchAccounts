"""
Battle.net Account Switcher - Auto-Capture + Profil-Swap (2 Roots).

Der Login/Session-Zustand liegt in ZWEI Ordnern, die gemeinsam getauscht werden:
  %APPDATA%\\Battle.net       (SavedAccountNames, *.config)
  %LOCALAPPDATA%\\Battle.net  (Account\\<ID>\\account.db + BrowserCaches\\<ID>\\
                              Network\\Cookies / Local Storage = Web-Session)
sync sichert den AKTIV eingeloggten Account (nur der hat eine gueltige
Session). switch spielt
beide Ordner zurueck und setzt den Ziel-Account an Position 1. Umgeht das
~5-Limit; reine Web-Caches werden ausgeschlossen. Nur fuer eigene Accounts.

Befehle: sync | watch | switch <email> | list | delete <email>
"""
from __future__ import annotations
import argparse, json, os, re, shutil, subprocess, sys, time
from datetime import datetime
from pathlib import Path

BNET_APPDATA = Path(os.environ.get("APPDATA", "")) / "Battle.net"
BNET_LOCAL = Path(os.environ.get("LOCALAPPDATA", "")) / "Battle.net"
CONFIG_FILE = BNET_APPDATA / "Battle.net.config"
ROOTS = [("APPDATA", BNET_APPDATA), ("LOCALAPPDATA", BNET_LOCAL)]
PROFILES_DIR = Path(__file__).resolve().parent / "bnet_profiles"
LAUNCHER_CANDIDATES = [
    Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Battle.net" / "Battle.net Launcher.exe",
    Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Battle.net" / "Battle.net Launcher.exe",
]
PROCESS_NAMES = ["Battle.net.exe", "Battle.net Launcher.exe", "Agent.exe", "BlizzardError.exe"]
# Grosse Web-/GPU-Caches ausschliessen; Cookies/Local Storage/Account-DB bleiben!
EXCLUDE_NAMES = {"Logs", "Crashes", "BrowserCrashpad", "Cache", "Code Cache",
                 "DawnCache", "GPUCache", "ShaderCache"}
EXCLUDE_SUFFIXES = {".log"}
META_FILE = "_switcher_meta.json"
WATCH_INTERVAL = 5


def is_battlenet_running() -> bool:
    raw = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Battle.net.exe"], capture_output=True).stdout
    return "Battle.net.exe" in (raw or b"").decode("utf-8", errors="replace")


def stop_battlenet() -> None:
    for name in PROCESS_NAMES:
        subprocess.run(["taskkill", "/F", "/IM", name], capture_output=True)


def start_battlenet() -> None:
    for launcher in LAUNCHER_CANDIDATES:
        if launcher.exists():
            subprocess.Popen([str(launcher)])
            return
    print("WARN: Battle.net Launcher nicht gefunden - bitte manuell starten.")


def _running_processes() -> list[str]:
    from bnet_shell import process_ids
    return [n for n in PROCESS_NAMES if process_ids(n)]


def ensure_closed(timeout: float = 15.0) -> None:
    """Beendet ALLE Battle.net-Prozesse (auch Agent.exe) und wartet, bis sie weg
    sind - sonst sind Dateien beim Kopieren/Loeschen noch gesperrt."""
    if not _running_processes():
        return
    print("Beende Battle.net ...")
    end = time.time() + timeout
    while (left := _running_processes()) and time.time() < end:
        stop_battlenet()
        time.sleep(0.5)
    if left:
        raise RuntimeError(f"Battle.net-Prozesse laufen noch: {', '.join(left)}")
    time.sleep(0.5)  # Dateihandles freigeben lassen


def _load_cfg(config_path: Path) -> dict | None:
    if not config_path.exists():
        return None
    try:
        with config_path.open("r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def all_emails_from_config(config_path: Path) -> list[str]:
    cfg = _load_cfg(config_path)
    if not cfg:
        return []
    raw = cfg.get("Client", {}).get("SavedAccountNames", "")
    return [a.strip().lower() for a in raw.split(",") if a.strip()]


def _email_from_config(config_path: Path) -> str | None:
    emails = all_emails_from_config(config_path)
    return emails[0] if emails else None


def current_email() -> str | None:
    return _email_from_config(CONFIG_FILE)


def set_first_account(email: str) -> None:
    cfg = _load_cfg(CONFIG_FILE)
    if not cfg:
        return
    names = [a for a in cfg.get("Client", {}).get("SavedAccountNames", "").split(",") if a]
    low = [n.strip().lower() for n in names]
    if email in low:
        names.insert(0, names.pop(low.index(email)))
        cfg.setdefault("Client", {})["SavedAccountNames"] = ",".join(names)
        with CONFIG_FILE.open("w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=4)


def email_to_dirname(email: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", email.strip().lower()).rstrip(". ")
    if not name or set(name) <= {"."}:
        raise ValueError(f"Ungueltige E-Mail fuer einen Profilordner: {email!r}")
    return name


def _ignore(_dir: str, names: list[str]) -> set[str]:
    return {n for n in names if n in EXCLUDE_NAMES or Path(n).suffix.lower() in EXCLUDE_SUFFIXES}


def profile_path(email: str) -> Path:
    return PROFILES_DIR / email_to_dirname(email)


def _read_meta(profile_dir: Path) -> dict:
    mp = profile_dir / META_FILE
    if mp.exists():
        try:
            return json.loads(mp.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {}


def list_profiles() -> list[dict]:
    if not PROFILES_DIR.exists():
        return []
    out = []
    for p in sorted(PROFILES_DIR.iterdir()):
        if p.is_dir() and not p.name.endswith((".tmp", ".old")):  # Reste abgebrochener Sicherungen
            m = _read_meta(p)
            out.append({"dir": p.name,
                        "email": m.get("email") or _email_from_config(p / "APPDATA" / "Battle.net.config"),
                        "saved_at": m.get("saved_at")})
    return out


def find_profile(email: str) -> dict | None:
    email = email.strip().lower()
    for p in list_profiles():
        if (p["email"] or "").lower() == email or p["dir"] == email_to_dirname(email):
            return p
    return None


def _snapshot(email: str) -> None:
    """Erst vollstaendig in einen Temp-Ordner kopieren, dann tauschen - schlaegt
    das Kopieren fehl, bleibt die bisherige Sicherung unangetastet."""
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    dest = profile_path(email)
    tmp, old = dest.with_name(dest.name + ".tmp"), dest.with_name(dest.name + ".old")
    for leftover in (tmp, old):
        if leftover.exists():
            shutil.rmtree(leftover)
    try:
        tmp.mkdir(parents=True)
        for sub, root in ROOTS:
            if root.exists():
                shutil.copytree(root, tmp / sub, ignore=_ignore)
        meta = {"email": email, "saved_at": datetime.now().isoformat(timespec="seconds")}
        (tmp / META_FILE).write_text(json.dumps(meta, indent=2), encoding="utf-8")
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    if dest.exists():
        dest.rename(old)
    tmp.rename(dest)
    shutil.rmtree(old, ignore_errors=True)


def _restore(src: Path) -> None:
    """Beide Battle.net-Ordner aus dem Snapshot zurueckspielen. Die aktuellen
    Ordner werden nur umbenannt und bei einem Fehler wiederhergestellt."""
    swapped = []  # (root, backup)
    try:
        for sub, root in ROOTS:
            snap = src / sub
            if not snap.exists():
                continue
            backup = root.with_name(root.name + ".switcher-backup")
            if backup.exists():
                shutil.rmtree(backup)
            if root.exists():
                root.rename(backup)
            swapped.append((root, backup))
            shutil.copytree(snap, root)
    except BaseException:
        for root, backup in reversed(swapped):
            shutil.rmtree(root, ignore_errors=True)
            if backup.exists():
                backup.rename(root)
        raise
    for _root, backup in swapped:
        shutil.rmtree(backup, ignore_errors=True)


def sync(update_known: bool = True, close_first: bool = False) -> tuple[list[str], list[str]]:
    """Sichert NUR den aktuell aktiven Account - nur dieser hat eine gueltige
    Login-Session. Rueckgabe: (neu_gesichert, aktualisiert)."""
    if not BNET_APPDATA.exists():
        return [], []
    email = current_email()
    if not email:
        return [], []
    if close_first:
        ensure_closed()
    if find_profile(email) is None:
        _snapshot(email)
        return [email], []
    if update_known:
        _snapshot(email)
        return [], [email]
    return [], []


def watch(interval: int = WATCH_INTERVAL) -> int:
    if not CONFIG_FILE.exists():
        print(f"Battle.net-Config nicht gefunden: {CONFIG_FILE}")
        return 1
    print(f"watch-Modus aktiv (Intervall {interval}s). Beenden mit Strg+C.")
    last_key = None
    try:
        while True:
            try:
                mtime = CONFIG_FILE.stat().st_mtime
            except OSError:
                mtime = None
            emails = all_emails_from_config(CONFIG_FILE)
            key = (tuple(emails), mtime)
            if emails and key != last_key:
                stamp = datetime.now().strftime("%H:%M:%S")
                try:
                    new, updated = sync(update_known=True)
                except (OSError, ValueError, shutil.Error) as e:  # z. B. Datei gerade gesperrt
                    print(f"[{stamp}] Sichern fehlgeschlagen (neuer Versuch): {e}")
                    time.sleep(interval)
                    continue
                for e in new:
                    print(f"[{stamp}] NEUER Account erfasst: {e}")
                for e in updated:
                    print(f"[{stamp}] Account aktualisiert: {e}")
                last_key = key
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nwatch-Modus beendet.")
        return 0


def switch(email: str, restart: bool = True) -> None:
    email = email.strip().lower()
    live = all_emails_from_config(CONFIG_FILE)
    if email in live:
        # Account ist bereits eingeloggt (koexistiert) -> nur Reihenfolge aendern
        # (klassische Methode). KEIN Ordner-Swap: der wuerde die frische, gueltige
        # Session des Zielaccounts mit einem alten Snapshot ueberschreiben.
        ensure_closed()
        set_first_account(email)
    else:
        # Account nicht mehr praesent (z.B. > 5) -> aus Snapshot wiederherstellen.
        target = find_profile(email)
        if not target:
            raise ValueError(f"'{email}' ist nicht eingeloggt und hat kein Profil. "
                             f"Vorhanden: {[p['email'] for p in list_profiles()]}")
        src = PROFILES_DIR / target["dir"]
        email = (target["email"] or email).lower()
        ensure_closed()  # VOR dem Sichern: laufendes Battle.net sperrt seine Dateien
        sync(update_known=True)
        _restore(src)
        set_first_account(email)
    if restart:
        print(f"Starte Battle.net mit Account: {email}")
        start_battlenet()


def delete_profile(email: str) -> None:
    target = find_profile(email)
    if not target:
        raise ValueError(f"Kein Profil fuer '{email}'.")
    shutil.rmtree(PROFILES_DIR / target["dir"])
    print(f"Profil '{target['email']}' geloescht.")


def _print_profiles() -> list[dict]:
    profiles = list_profiles()
    if not profiles:
        print("Noch keine Profile gespeichert.")
        return profiles
    active = current_email()
    print("Gespeicherte Accounts:\n")
    for i, p in enumerate(profiles, 1):
        mark = "  <- aktuell aktiv" if (p["email"] and p["email"] == active) else ""
        print(f"  {i}. {p['email'] or p['dir']}{mark}")
    return profiles


def interactive() -> int:
    new, _ = sync(update_known=False)
    for e in new:
        print(f"Automatisch gesichert: {e}")
    profiles = _print_profiles()
    if not profiles:
        print("In Battle.net einloggen, dann `python bnet_switcher.py sync`.")
        return 1
    choice = input(f"\nZu welchem Account wechseln? (1-{len(profiles)}): ").strip()
    if not choice.isdigit() or not (1 <= int(choice) <= len(profiles)):
        print("Ungueltige Auswahl.")
        return 1
    switch(profiles[int(choice) - 1]["email"])
    print("Fertig.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Battle.net Account Switcher")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("list")
    sub.add_parser("sync")
    pw = sub.add_parser("watch")
    pw.add_argument("--interval", type=int, default=WATCH_INTERVAL)
    ps = sub.add_parser("switch"); ps.add_argument("email")
    pd = sub.add_parser("delete"); pd.add_argument("email")
    args = parser.parse_args(argv)
    try:
        if args.cmd is None:
            return interactive()
        if args.cmd == "list":
            _print_profiles(); return 0
        if args.cmd == "sync":
            new, updated = sync(update_known=True)
            if not new and not updated:
                print("Kein aktiver Account erkennbar / nichts Neues.")
            for e in new:
                print(f"Neuer Account gesichert: {e}")
            for e in updated:
                print(f"Account aktualisiert: {e}")
            return 0
        if args.cmd == "watch":
            return watch(args.interval)
        if args.cmd == "switch":
            switch(args.email); return 0
        if args.cmd == "delete":
            delete_profile(args.email); return 0
    except (OSError, ValueError, RuntimeError, shutil.Error) as e:
        print(f"Fehler: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
