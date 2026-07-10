"""
Battle.net Account Switcher (erster Prototyp)
=============================================

Wechselt zwischen bereits eingeloggten Battle.net-Accounts, indem die lokale
Konfigurationsdatei manipuliert wird. Das ist die etablierte Methode, die auch
Tools wie fredemmott/battle-net-account-switcher, BNetSwitcher und TcNo verwenden.

Funktionsweise
--------------
- Battle.net speichert die zuletzt genutzten Accounts unter
  ``%APPDATA%\\Battle.net\\Battle.net.config`` im Feld
  ``Client.SavedAccountNames`` (kommagetrennte Liste von E-Mail-Adressen).
- Der ERSTE Eintrag der Liste wird beim Start automatisch eingeloggt
  (sofern beim ersten Login "Passwort merken" aktiv war).
- Zum Wechseln: Battle.net beenden -> gewuenschten Account an Position 1
  schieben -> Config speichern -> Launcher neu starten.

WICHTIG: Dieses Skript speichert KEINE Passwoerter. Battle.net selbst merkt sich
das Passwort pro Account nach dem ersten Login. Beim ersten Wechsel zu einem
neuen Account fragt Battle.net einmalig nach dem Passwort.

Nur fuer die eigenen Accounts gedacht.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# Konfiguration / Pfade
# ---------------------------------------------------------------------------

CONFIG_PATH = Path(os.environ.get("APPDATA", "")) / "Battle.net" / "Battle.net.config"

# Uebliche Installationspfade des Launchers. Erster gefundener wird genutzt.
LAUNCHER_CANDIDATES = [
    Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
    / "Battle.net" / "Battle.net Launcher.exe",
    Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
    / "Battle.net" / "Battle.net Launcher.exe",
]

# Prozesse, die vor dem Wechsel beendet werden muessen.
PROCESS_NAMES = ["Battle.net.exe", "Battle.net Launcher.exe", "Agent.exe"]


# ---------------------------------------------------------------------------
# Config lesen / schreiben
# ---------------------------------------------------------------------------

def load_config() -> dict:
    if not CONFIG_PATH.exists():
        raise FileNotFoundError(f"Battle.net-Config nicht gefunden: {CONFIG_PATH}")
    with CONFIG_PATH.open("r", encoding="utf-8-sig") as f:
        return json.load(f)


def save_config(config: dict) -> None:
    # Sicherheitskopie anlegen, bevor geschrieben wird.
    backup = CONFIG_PATH.with_suffix(".config.switcher-backup")
    shutil.copy2(CONFIG_PATH, backup)
    with CONFIG_PATH.open("w", encoding="utf-8") as f:
        json.dump(config, f, indent=4)


def get_accounts(config: dict) -> list[str]:
    raw = config.get("Client", {}).get("SavedAccountNames", "")
    return [a for a in raw.split(",") if a]


def set_accounts(config: dict, accounts: list[str]) -> None:
    config.setdefault("Client", {})["SavedAccountNames"] = ",".join(accounts)


# ---------------------------------------------------------------------------
# Prozesssteuerung (Windows)
# ---------------------------------------------------------------------------

def is_battlenet_running() -> bool:
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq Battle.net.exe"],
        capture_output=True, text=True,
    )
    return "Battle.net.exe" in result.stdout


def stop_battlenet() -> None:
    for name in PROCESS_NAMES:
        subprocess.run(
            ["taskkill", "/F", "/IM", name],
            capture_output=True, text=True,
        )


def start_battlenet() -> None:
    for launcher in LAUNCHER_CANDIDATES:
        if launcher.exists():
            subprocess.Popen([str(launcher)])
            return
    print("WARN: Battle.net Launcher nicht gefunden - bitte manuell starten.")


# ---------------------------------------------------------------------------
# Kernlogik
# ---------------------------------------------------------------------------

def switch_account(target: str, restart: bool = True) -> None:
    """Schiebt ``target`` an Position 1 und startet Battle.net neu."""
    config = load_config()
    accounts = get_accounts(config)

    if target not in accounts:
        raise ValueError(f"Account '{target}' nicht in gespeicherten Accounts: {accounts}")

    reordered = [target] + [a for a in accounts if a != target]
    set_accounts(config, reordered)

    if is_battlenet_running():
        print("Beende Battle.net ...")
        stop_battlenet()
        time.sleep(2)

    print("Aktualisiere Konfigurationsdatei ...")
    save_config(config)

    if restart:
        print(f"Starte Battle.net mit Account: {target}")
        start_battlenet()


# ---------------------------------------------------------------------------
# Einfaches interaktives CLI
# ---------------------------------------------------------------------------

def main() -> int:
    try:
        config = load_config()
    except FileNotFoundError as e:
        print(e)
        return 1

    accounts = get_accounts(config)
    if not accounts:
        print("Keine gespeicherten Accounts gefunden. Bitte zuerst in Battle.net "
              "mit 'Passwort merken' einloggen.")
        return 1

    print("Gespeicherte Accounts:\n")
    for i, acc in enumerate(accounts, 1):
        marker = "  (aktuell aktiv)" if i == 1 else ""
        print(f"  {i}. {acc}{marker}")

    print()
    choice = input(f"Auswahl (1-{len(accounts)}): ").strip()
    if not choice.isdigit() or not (1 <= int(choice) <= len(accounts)):
        print("Ungueltige Auswahl.")
        return 1

    target = accounts[int(choice) - 1]
    switch_account(target)
    print("Fertig.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
