"""
Battle.net Login-Speicherort-Diagnose (v2, inkl. Credential-Manager-WERTE).

Findet heraus, WO Battle.net den Login-Token ablegt. Vergleicht Dateien UND die
tatsaechlichen Werte im Windows-Anmeldeinformationsspeicher (via pywin32) vor
und nach einem Account-Wechsel.

Ablauf (Battle.net jeweils VORHER schliessen):
  1. Mit Account A eingeloggt:   python bnet_diag.py mark A
  2. Account B eingeloggt:       python bnet_diag.py mark B
  3.                             python bnet_diag.py diff A B
Ergebnis (die diff-Ausgabe) bitte zurueckgeben.
"""
from __future__ import annotations
import hashlib, json, os, subprocess, sys
from pathlib import Path

APPDATA = os.environ.get("APPDATA", "")
LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
PROGRAMDATA = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
ROOTS = {
    "APPDATA\\Battle.net": Path(APPDATA) / "Battle.net",
    "LOCALAPPDATA\\Battle.net": Path(LOCALAPPDATA) / "Battle.net",
    "ProgramData\\Battle.net": Path(PROGRAMDATA) / "Battle.net",
}
MARKS_DIR = Path(__file__).resolve().parent / "bnet_diag_marks"
HASH_MAX = 8 * 1024 * 1024
SKIP_DIR_NAMES = {"Logs", "Crashes", "BrowserCrashpad", "GPUCache", "ShaderCache", "DawnCache"}


def _sha1_file(path: Path) -> str:
    h = hashlib.sha1()
    try:
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return "?"


def _fingerprint_root(root: Path) -> dict:
    fp = {}
    if not root.exists():
        return fp
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES]
        for name in filenames:
            p = Path(dirpath) / name
            try:
                st = p.stat()
            except OSError:
                continue
            rel = str(p.relative_to(root))
            digest = _sha1_file(p) if st.st_size <= HASH_MAX else "big"
            fp[rel] = f"{st.st_size}:{int(st.st_mtime)}:{digest}"
    return fp


def _ensure_pywin32() -> bool:
    try:
        import win32cred  # noqa
        return True
    except ImportError:
        print("pywin32 fehlt - installiere es (einmalig) ...")
        subprocess.run([sys.executable, "-m", "pip", "install", "pywin32"], capture_output=True)
        try:
            import win32cred  # noqa
            return True
        except ImportError:
            print("pywin32 konnte nicht installiert werden - Credential-Werte werden uebersprungen.")
            return False


def _credman_values() -> dict:
    """TargetName -> 'len:sha1(blob)' fuer ALLE Credentials des Benutzers."""
    if not _ensure_pywin32():
        return {}
    import win32cred
    out = {}
    try:
        creds = win32cred.CredEnumerate(None, 0)
    except Exception as e:  # noqa
        print("CredEnumerate-Fehler:", e)
        return {}
    for c in creds or []:
        name = c.get("TargetName", "?")
        blob = c.get("CredentialBlob") or b""
        if isinstance(blob, str):
            blob = blob.encode("utf-16-le", "replace")
        out[name] = f"{len(blob)}:{hashlib.sha1(blob).hexdigest()}"
    return out


def mark(label: str) -> int:
    MARKS_DIR.mkdir(parents=True, exist_ok=True)
    data = {"roots": {}, "credman": _credman_values()}
    for name, root in ROOTS.items():
        data["roots"][name] = _fingerprint_root(root)
    (MARKS_DIR / f"mark_{label}.json").write_text(json.dumps(data), encoding="utf-8")
    total = sum(len(v) for v in data["roots"].values())
    print(f"Marke '{label}': {total} Dateien, {len(data['credman'])} Credential-Eintraege erfasst.")
    return 0


def _load(label: str) -> dict:
    p = MARKS_DIR / f"mark_{label}.json"
    if not p.exists():
        raise FileNotFoundError(f"Keine Marke '{label}'. Zuerst `python bnet_diag.py mark {label}`.")
    return json.loads(p.read_text(encoding="utf-8"))


def diff(a: str, b: str) -> int:
    da, db = _load(a), _load(b)
    print(f"\n=== Aenderungen zwischen '{a}' und '{b}' ===\n")
    any_change = False
    for name in ROOTS:
        fa, fb = da["roots"].get(name, {}), db["roots"].get(name, {})
        keys = set(fa) | set(fb)
        changed = [k for k in keys if fa.get(k) != fb.get(k)]
        if changed:
            any_change = True
            print(f"[{name}]  {len(changed)} Datei(en) geaendert/neu/weg")
            for k in sorted(changed)[:15]:
                print(f"    ~ {k}")
            if len(changed) > 15:
                print(f"    ... (+{len(changed) - 15} weitere)")
            print()
    ca, cb = da.get("credman", {}), db.get("credman", {})
    ckeys = set(ca) | set(cb)
    cchanged = [k for k in ckeys if ca.get(k) != cb.get(k)]
    print("=== Credential Manager (Werte!) ===")
    if not ca and not cb:
        print("  (keine Werte erfasst - pywin32 nicht verfuegbar)")
    elif cchanged:
        any_change = True
        print("  >>> WERT-AENDERUNGEN gefunden - Login-Token liegt HIER: <<<")
        for k in sorted(cchanged):
            print(f"    ~ {k}")
    else:
        print(f"  Keine Wert-Aenderung ({len(ca)} Eintraege gleich).")
        print("  => Token NICHT im Credential Manager (eher serverseitige Session).")
    print()
    if not any_change:
        print("Keine Unterschiede - wurde wirklich der Account gewechselt?")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(__doc__)
        return 0
    cmd = argv[0]
    try:
        if cmd == "mark" and len(argv) == 2:
            return mark(argv[1])
        if cmd == "diff" and len(argv) == 3:
            return diff(argv[1], argv[2])
    except FileNotFoundError as e:
        print(f"Fehler: {e}")
        return 1
    print("Verwendung: bnet_diag.py mark <Label>  |  bnet_diag.py diff <LabelA> <LabelB>")
    return 1


if __name__ == "__main__":
    sys.exit(main())
