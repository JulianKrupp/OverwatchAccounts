"""
UIA-Pruefskript: Kann Battle.net ueber die Windows-UI-Automation-API bedient
werden (Elemente direkt ansprechen statt Mausklicks)?

Ausfuehren, WAEHREND der Battle.net-Login-Screen ('Willkommen zurueck' bzw.
'Anmelden oder registrieren') offen ist:

  pip install pywinauto
  python bnet_probe.py

Es schreibt den vollstaendigen UIA-Baum nach 'bnet_uia_dump.txt' und zeigt eine
Kurzuebersicht aller bedienbaren Elemente (Edit-Felder, Buttons, Links,
Checkboxen). Die Konsolenausgabe bitte zurueckgeben.
"""
from __future__ import annotations
import subprocess, sys
from pathlib import Path

DUMP = Path(__file__).resolve().parent / "bnet_uia_dump.txt"
INTERESTING = {"Edit", "Button", "Hyperlink", "CheckBox", "Text", "ComboBox"}


def bnet_pids() -> set[int]:
    pids = set()
    for img in ("Battle.net.exe", "Battle.net Launcher.exe"):
        raw = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {img}", "/FO", "CSV", "/NH"],
                             capture_output=True).stdout
        for line in (raw or b"").decode("utf-8", "replace").splitlines():
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) >= 2 and parts[1].isdigit():
                pids.add(int(parts[1]))
    return pids


def main() -> int:
    try:
        from pywinauto import Desktop
    except ImportError:
        print("pywinauto fehlt. Installiere: pip install pywinauto")
        return 1

    pids = bnet_pids()
    print(f"Battle.net-Prozesse (PIDs): {sorted(pids) or '(keine gefunden - ist Battle.net offen?)'}")
    desk = Desktop(backend="uia")

    windows = []
    for w in desk.windows():
        try:
            if w.process_id() in pids:
                windows.append(w)
        except Exception:  # noqa
            continue
    # Fallback: nach Titel, falls PID-Zuordnung nichts ergibt
    if not windows:
        for w in desk.windows():
            try:
                if "battle.net" in (w.window_text() or "").lower() and w.rectangle().width() > 200:
                    windows.append(w)
            except Exception:  # noqa
                continue

    if not windows:
        print("Kein Battle.net-Fenster ueber UIA gefunden.")
        return 1

    found = []
    with DUMP.open("w", encoding="utf-8") as out:
        for w in windows:
            title = ""
            try:
                title = w.window_text()
            except Exception:  # noqa
                pass
            out.write(f"\n===== Fenster: '{title}' (PID {w.process_id()}) =====\n")
            print(f"\nFenster: '{title}' (PID {w.process_id()})")
            # Vollstaendiger Baum in die Datei
            try:
                import io, contextlib
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    w.print_control_identifiers(depth=None)
                out.write(buf.getvalue())
            except Exception as e:  # noqa
                out.write(f"[print_control_identifiers-Fehler: {e}]\n")
            # Kurzuebersicht bedienbarer Elemente
            try:
                for c in w.descendants():
                    try:
                        ct = c.element_info.control_type
                        if ct in INTERESTING:
                            name = (c.window_text() or "").strip()
                            found.append((ct, name))
                    except Exception:  # noqa
                        continue
            except Exception as e:  # noqa
                print(f"  descendants-Fehler: {e}")

    print("\n--- Bedienbare Elemente (Typ : Name) ---")
    if not found:
        print("  KEINE gefunden -> UIA legt die Elemente wahrscheinlich nicht offen.")
    else:
        for ct, name in found:
            print(f"  {ct:10} : {name!r}")
    print(f"\nVollstaendiger Baum: {DUMP}")
    print(f"Anzahl bedienbarer Elemente: {len(found)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
