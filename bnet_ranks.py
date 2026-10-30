"""
Overwatch-Raenge ueber die OverFast API (https://overfast-api.tekrop.fr).

Die API liest das oeffentliche Karriereprofil - bei privaten Profilen gibt es
keine Raenge. Benoetigt den vollen BattleTag (Name#1234); den kennt Battle.net
lokal fuer alle Accounts, die schon einmal auf diesem PC eingeloggt waren
(%LOCALAPPDATA%\\Battle.net\\CachedData.db, Tabelle login_cache).
"""
from __future__ import annotations
import json, os, sqlite3, time, urllib.error, urllib.parse, urllib.request

API = "https://overfast-api.tekrop.fr/players/{}/summary"
CACHE_DB = os.path.expandvars(r"%LOCALAPPDATA%\Battle.net\CachedData.db")
MAX_AGE = 30 * 60  # Sekunden, danach neu abfragen
ROLES = (("tank", "Tank"), ("damage", "Schaden"), ("support", "Unterstützung"))
DIVISIONS = {
    "bronze": ("Bronze", "#B0703C"), "silver": ("Silber", "#B8C0CC"), "gold": ("Gold", "#E8B53A"),
    "platinum": ("Platin", "#4FC1B8"), "diamond": ("Diamant", "#6FA8FF"), "master": ("Meister", "#3DD68C"),
    "grandmaster": ("Großmeister", "#B57BFF"), "champion": ("Champion", "#FF7A45"),
    "ultimate": ("Champion", "#FF7A45"),
}


def known_battletags() -> list[str]:
    """Alle BattleTags, die Battle.net auf diesem PC zwischengespeichert hat."""
    try:
        con = sqlite3.connect(f"file:{CACHE_DB}?mode=ro&immutable=1", uri=True)
        rows = con.execute("SELECT DISTINCT battle_tag FROM login_cache").fetchall()
        con.close()
    except sqlite3.Error:
        return []
    return sorted({r[0] for r in rows if "#" in (r[0] or "")}, key=str.lower)


def battletag_for(display_name: str | None) -> str | None:
    """Voller BattleTag zum Anzeigenamen aus dem Client - nur wenn eindeutig."""
    if not display_name:
        return None
    hits = [t for t in known_battletags() if t.split("#")[0].lower() == display_name.lower()]
    return hits[0] if len(hits) == 1 else None


def fetch(battletag: str) -> dict:
    """{'status': 'ok'|'private'|'not_found'|'error', 'roles': {role: (division, tier)}, ...}"""
    url = API.format(urllib.parse.quote(battletag.replace("#", "-")))
    req = urllib.request.Request(url, headers={"User-Agent": "BnetAccountSwitcher/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        return {"status": "not_found" if e.code == 404 else "error", "error": f"HTTP {e.code}", "t": time.time()}
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        return {"status": "error", "error": str(e), "t": time.time()}

    pc = ((data.get("competitive") or {}).get("pc")) or {}
    roles = {role: (r["division"], r["tier"]) for role, _ in ROLES if (r := pc.get(role))}
    return {"status": "ok" if roles else "private", "roles": roles, "season": pc.get("season"),
            "t": time.time()}


def cached_or_fetch(battletag: str, cache: dict, force: bool = False) -> dict:
    entry = cache.get(battletag)
    if force or not entry or entry.get("status") == "error" or time.time() - entry.get("t", 0) > MAX_AGE:
        entry = fetch(battletag)
        cache[battletag] = entry
    return entry


def label(division: str, tier: int) -> tuple[str, str]:
    name, color = DIVISIONS.get(division, (division.title(), "#8A93A6"))
    return f"{name} {tier}", color
