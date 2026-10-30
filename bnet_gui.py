"""
Oberfläche fuer den Battle.net Account-Wechsel (customtkinter).

Start: BnetSwitcher.bat, Startmenue-Eintrag  oder  python bnet_gui.py
  --minimized   minimiert starten (Autostart)
  --watch       unsichtbarer Waechter: oeffnet die Oberflaeche, wenn Battle.net startet
Die eigentliche Automatik steckt in bnet_login.py, die Raenge in bnet_ranks.py.
"""
from __future__ import annotations
import sys, threading, time
import tkinter as tk

sys.coinit_flags = 0  # COM als MTA, damit UIA-Objekte von allen Threads nutzbar sind
import comtypes  # noqa: E402
import customtkinter as ctk  # noqa: E402

import bnet_login as bnet  # noqa: E402
import bnet_ranks as ranks  # noqa: E402
import bnet_shell as shell  # noqa: E402
from bnet_auto import ConfigError, load_config, save_config  # noqa: E402

ACCENT, ACCENT_HOVER = "#148EFF", "#0F74D1"
OK, WARN, ERR, MUTED = "#3DD68C", "#F5B83D", "#FF5C5C", "#8A93A6"
CARD, CARD_ACTIVE, HOVER = "#1E2330", "#1B2B40", "#2A3142"
STATE_TEXT = {
    "not_running": ("Battle.net läuft nicht", MUTED),
    "hidden":      ("Battle.net läuft im Hintergrund", MUTED),
    "starting":    ("Battle.net startet ...", WARN),
    "login":       ("Nicht eingeloggt", WARN),
    "home":        ("Eingeloggt", OK),
}
ROLE_SHORT = {"tank": "Tank", "damage": "DPS", "support": "Sup"}
REFRESH_MS = 5000


def _in_background(fn, done=None):
    """fn im Hintergrund-Thread (eigene COM-Initialisierung fuer UIA)."""
    def run():
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:  # Thread ist bereits initialisiert
            pass
        try:
            result, error = fn(), None
        except Exception as e:  # noqa
            result, error = None, e
        if done:
            done(result, error)
    threading.Thread(target=run, daemon=True).start()


class AccountDialog(ctk.CTkToplevel):
    """Account anlegen oder bearbeiten (Passwort leer = unveraendert)."""

    def _toggle_store(self):
        on = bool(self.store_pw.get())
        self.pw.configure(state="normal" if on else "disabled")
        if not on:
            self.pw.delete(0, "end")

    def __init__(self, master, on_save, email: str = "", battletag: str = ""):
        super().__init__(master)
        self.editing = bool(email)
        self.title("Account bearbeiten" if self.editing else "Account hinzufügen")
        self.resizable(False, False)
        self.on_save = on_save
        self.configure(padx=20, pady=16)
        self.after(250, lambda: self.iconbitmap(str(shell.ICON)))

        ctk.CTkLabel(self, text="E-Mail-Adresse", anchor="w").pack(fill="x")
        self.email = ctk.CTkEntry(self, width=300, placeholder_text="name@beispiel.de")
        self.email.pack(pady=(2, 10))
        self.original_email = email
        if email:
            self.email.insert(0, email)

        self.had_pw = self.editing and bnet.has_password(email)
        ctk.CTkLabel(self, text="Passwort", anchor="w").pack(fill="x")
        self.pw = ctk.CTkEntry(self, width=300, show="•",
                               placeholder_text="leer lassen = unverändert" if self.had_pw else "")
        self.pw.pack(pady=(2, 4))
        self.store_pw = tk.BooleanVar(value=self.had_pw or not self.editing)
        ctk.CTkCheckBox(self, text="Passwort speichern", variable=self.store_pw, command=self._toggle_store,
                        checkbox_width=18, checkbox_height=18).pack(anchor="w", pady=(2, 2))
        ctk.CTkLabel(self, text="Ohne gespeichertes Passwort meldet die App bis zum Passwortfeld an; "
                                "das Passwort gibst du dann selbst in Battle.net ein.",
                     text_color=MUTED, font=ctk.CTkFont(size=11), wraplength=300, justify="left").pack(
            fill="x", pady=(0, 10))
        self._toggle_store()

        ctk.CTkLabel(self, text="BattleTag (für Ränge, optional)", anchor="w").pack(fill="x")
        self.tag = ctk.CTkComboBox(self, width=300, values=ranks.known_battletags())
        self.tag.set(battletag)
        self.tag.pack(pady=(2, 4))
        ctk.CTkLabel(self, text="Gespeicherte Passwörter liegen verschlüsselt in der Windows-"
                                "Anmeldeinformationsverwaltung. Der BattleTag wird nach dem ersten Wechsel "
                                "automatisch erkannt.",
                     text_color=MUTED, font=ctk.CTkFont(size=11), wraplength=300, justify="left").pack(fill="x")
        self.error = ctk.CTkLabel(self, text="", text_color=ERR)
        self.error.pack(fill="x")

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", pady=(6, 0))
        ctk.CTkButton(bar, text="Speichern", width=120, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      command=self.save).pack(side="right")
        ctk.CTkButton(bar, text="Abbrechen", width=100, fg_color="transparent", border_width=1,
                      text_color=("gray10", "gray90"), command=self.destroy).pack(side="right", padx=8)

        self.bind("<Return>", lambda _e: self.save())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.transient(master)
        self.after(50, self._focus)

    def _focus(self):
        self.grab_set()
        (self.pw if self.editing else self.email).focus_set()

    def save(self):
        email, pw, tag = self.email.get().strip().lower(), self.pw.get(), self.tag.get().strip()
        store = bool(self.store_pw.get())
        if "@" not in email:
            self.error.configure(text="Bitte eine gültige E-Mail-Adresse eingeben.")
            return
        if email != self.original_email and email in load_config()["accounts"]:
            self.error.configure(text="Diese E-Mail-Adresse ist bereits gespeichert.")
            return
        if store and not pw and not self.had_pw:
            self.error.configure(text="Bitte ein Passwort eingeben oder „Passwort speichern“ abwählen.")
            return
        if tag and "#" not in tag:
            self.error.configure(text="BattleTag bitte mit Nummer, z. B. Name#1234.")
            return
        self.on_save(email, pw, store, tag)
        self.destroy()


class App(ctk.CTk):
    def __init__(self, minimized: bool = False):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.title(shell.APP_NAME)
        self.geometry("460x700")
        self.minsize(440, 560)
        self.after(250, lambda: self.iconbitmap(str(shell.ICON)))  # CTk setzt sonst sein eigenes Icon

        self.busy = False
        self.state_name = None
        self.current_tag = None   # Anzeigename im Client, z. B. "Blade"
        self.rank_cache = load_config().get("ranks", {})
        self._migrate_battletags()

        # Kopf: Zustand von Battle.net
        head = ctk.CTkFrame(self, corner_radius=12)
        head.pack(fill="x", padx=16, pady=(16, 8))
        self.dot = ctk.CTkLabel(head, text="●", text_color=MUTED, font=ctk.CTkFont(size=18))
        self.dot.pack(side="left", padx=(14, 6), pady=12)
        info = ctk.CTkFrame(head, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True)
        self.state_lbl = ctk.CTkLabel(info, text="Prüfe Battle.net ...", anchor="w",
                                      font=ctk.CTkFont(size=14, weight="bold"))
        self.state_lbl.pack(fill="x")
        self.tag_lbl = ctk.CTkLabel(info, text="", anchor="w", text_color=MUTED)
        self.tag_lbl.pack(fill="x")
        ctk.CTkButton(head, text="↻", width=34, fg_color="transparent", hover_color=HOVER,
                      font=ctk.CTkFont(size=16), command=self.refresh_all).pack(side="right", padx=10)

        # Accountliste
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(8, 0))
        ctk.CTkLabel(top, text="Accounts", font=ctk.CTkFont(size=13, weight="bold")).pack(side="left")
        ctk.CTkButton(top, text="+ Hinzufügen", width=110, height=28, fg_color=ACCENT,
                      hover_color=ACCENT_HOVER, command=self.add_account).pack(side="right")
        self.list = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.list.pack(fill="both", expand=True, padx=10, pady=6)

        # Fuss: Fortschritt, Status, Einstellungen
        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=16, pady=(0, 14))
        self.progress = ctk.CTkProgressBar(foot, mode="indeterminate", height=4, progress_color=ACCENT)
        self.status = ctk.CTkLabel(foot, text="", anchor="w", text_color=MUTED, wraplength=420, justify="left")
        self.status.pack(fill="x", pady=(0, 6))

        opts = ctk.CTkFrame(foot, corner_radius=10)
        opts.pack(fill="x")
        ctk.CTkLabel(opts, text="Einstellungen", anchor="w",
                     font=ctk.CTkFont(size=12, weight="bold")).pack(fill="x", padx=12, pady=(8, 2))
        self.allow_game = tk.BooleanVar(value=load_config().get("allow_game", True))
        self.autostart = tk.BooleanVar(value=shell.autostart_enabled())
        self.watch = tk.BooleanVar(value=shell.watch_enabled())
        for text, var, cmd in (
            ("Auch wechseln, wenn Overwatch läuft", self.allow_game, self._save_allow_game),
            ("Mit Windows starten (minimiert)", self.autostart, self._toggle_autostart),
            ("Automatisch öffnen, wenn Battle.net startet", self.watch, self._toggle_watch),
        ):
            ctk.CTkCheckBox(opts, text=text, variable=var, command=cmd,
                            checkbox_width=18, checkbox_height=18).pack(anchor="w", padx=12, pady=3)
        ctk.CTkLabel(opts, text="An die Taskleiste anheften: Rechtsklick auf das Symbol in der Taskleiste "
                                "→ „An Taskleiste anheften“.", text_color=MUTED, anchor="w", justify="left",
                     font=ctk.CTkFont(size=11), wraplength=400).pack(fill="x", padx=12, pady=(2, 8))

        self.render_accounts()
        self.refresh_state()
        self.refresh_ranks()
        self.after(REFRESH_MS, self._auto_refresh)
        if minimized:
            self.after(300, self.iconify)

    # --- Zustand --------------------------------------------------------------
    def refresh_all(self):
        self.refresh_state()
        self.refresh_ranks(force=True)

    def refresh_state(self):
        _in_background(lambda: (bnet.state(), bnet.current_account()),
                       lambda res, err: self.after(0, self._show_state, res, err))

    def _auto_refresh(self):
        if not self.busy and self.state() != "iconic":
            self.refresh_state()
        self.after(REFRESH_MS, self._auto_refresh)

    def _show_state(self, res, err):
        if err:
            self.state_lbl.configure(text="Zustand unbekannt")
            self.tag_lbl.configure(text=str(err))
            return
        name, tag = res
        text, color = STATE_TEXT.get(name, (name, MUTED))
        self.dot.configure(text_color=color)
        self.state_lbl.configure(text=text)
        self.tag_lbl.configure(text=tag or "")
        if (name, tag) != (self.state_name, self.current_tag):
            self.state_name, self.current_tag = name, tag
            self.render_accounts()

    # --- Raenge ---------------------------------------------------------------
    def refresh_ranks(self, force: bool = False):
        tags = [t for t in load_config().get("battletags", {}).values() if t]
        if not tags:
            return
        cache = dict(self.rank_cache)

        def work():
            for t in tags:
                ranks.cached_or_fetch(t, cache, force)
            return cache
        _in_background(work, lambda res, err: self.after(0, self._ranks_loaded, res))

    def _ranks_loaded(self, cache):
        if not cache:
            return
        self.rank_cache = cache
        cfg = load_config()
        cfg["ranks"] = cache
        save_config(cfg)
        self.render_accounts()

    def _rank_row(self, parent, battletag: str | None):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        small = ctk.CTkFont(size=11)
        if not battletag:
            ctk.CTkLabel(row, text="Rang: BattleTag fehlt (⋯ → Bearbeiten)", text_color=MUTED, font=small,
                         height=18).pack(side="left")
            return row
        entry = self.rank_cache.get(battletag)
        if not entry:
            ctk.CTkLabel(row, text="Ränge werden geladen ...", text_color=MUTED, font=small,
                         height=18).pack(side="left")
            return row
        status = entry.get("status")
        if status != "ok":
            text = {"private": "Profil privat – keine Ränge sichtbar",
                    "not_found": "Profil nicht gefunden"}.get(status, "Ränge nicht abrufbar")
            ctk.CTkLabel(row, text=text, text_color=MUTED, font=small, height=18).pack(side="left")
            return row
        for role, _ in ranks.ROLES:
            if role not in entry["roles"]:
                continue
            division, tier = entry["roles"][role]
            text, color = ranks.label(division, tier)
            chip = ctk.CTkFrame(row, corner_radius=6, fg_color="#151922")
            chip.pack(side="left", padx=(0, 4))
            ctk.CTkLabel(chip, text=ROLE_SHORT[role], text_color=MUTED, font=small, height=18).pack(
                side="left", padx=(6, 2))
            ctk.CTkLabel(chip, text=text, text_color=color, font=ctk.CTkFont(size=11, weight="bold"),
                         height=18).pack(side="left", padx=(0, 6))
        return row

    # --- Accounts -------------------------------------------------------------
    def _migrate_battletags(self):
        """Fruehere Anzeigenamen ('tags') in volle BattleTags uebersetzen."""
        cfg = load_config()
        bt = cfg.setdefault("battletags", {})
        changed = False
        for email, name in cfg.get("tags", {}).items():
            if email not in bt and (full := ranks.battletag_for(name)):
                bt[email], changed = full, True
        if changed:
            save_config(cfg)

    def render_accounts(self):
        for child in self.list.winfo_children():
            child.destroy()
        cfg = load_config()
        battletags = cfg.get("battletags", {})
        if not cfg["accounts"]:
            ctk.CTkLabel(self.list, text="Noch keine Accounts gespeichert.\nÜber \"+ Hinzufügen\" anlegen.",
                         text_color=MUTED, justify="center").pack(pady=40)
            return
        for email in cfg["accounts"]:
            bt = battletags.get(email)
            name = bt.split("#")[0] if bt else email.split("@")[0]
            active = bool(bt) and self.current_tag is not None and name.lower() == self.current_tag.lower()
            card = ctk.CTkFrame(self.list, corner_radius=10, fg_color=CARD_ACTIVE if active else CARD,
                                border_width=1 if active else 0, border_color=ACCENT)
            card.pack(fill="x", padx=6, pady=4)
            # Grid: Zeile 0 = Name/E-Mail | Button | Menue, Zeile 1 = Raenge ueber die volle Breite.
            # Nur Spalte 0 waechst/schrumpft - die Buttons behalten immer ihren Platz.
            card.grid_columnconfigure(0, weight=1)
            text = ctk.CTkFrame(card, fg_color="transparent")
            text.grid(row=0, column=0, sticky="ew", padx=(14, 4), pady=(10, 0))
            title = ctk.CTkFrame(text, fg_color="transparent")
            title.pack(fill="x")
            ctk.CTkLabel(title, text=name, anchor="w", font=ctk.CTkFont(size=14, weight="bold"),
                         height=20).pack(side="left")
            if bt:
                ctk.CTkLabel(title, text="#" + bt.split("#")[1], anchor="w", text_color=MUTED,
                             height=20).pack(side="left", padx=(2, 0))
            sub = email if bnet.has_password(email) else f"{email}  ·  Passwort selbst eingeben"
            ctk.CTkLabel(text, text=sub, anchor="w", text_color=MUTED, font=ctk.CTkFont(size=11),
                         height=16).pack(fill="x")
            self._rank_row(card, bt).grid(row=1, column=0, columnspan=3, sticky="w", padx=14, pady=(6, 10))

            menu_btn = ctk.CTkButton(card, text="⋯", width=30, fg_color="transparent", hover_color=HOVER)
            menu_btn.configure(command=lambda e=email, b=menu_btn: self._account_menu(e, b))
            menu_btn.grid(row=0, column=2, padx=(0, 8), pady=(10, 0))
            if active:
                ctk.CTkLabel(card, text="Aktiv", text_color=OK, width=90).grid(row=0, column=1, padx=4,
                                                                               pady=(10, 0))
            else:
                ctk.CTkButton(card, text="Wechseln", width=90, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                              state="disabled" if self.busy else "normal",
                              command=lambda e=email: self.switch(e)).grid(row=0, column=1, padx=4,
                                                                           pady=(10, 0))

    def _account_menu(self, email, button):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Bearbeiten", command=lambda: self.add_account(email))
        menu.add_command(label="Entfernen", command=lambda: self.remove_account(email))
        menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())

    def add_account(self, email: str = ""):
        def save(mail, pw, store, tag):
            if email and mail != email:
                bnet.rename_account(email, mail)  # Passwort/BattleTag wandern mit
            if not store:
                bnet.save_account(mail, None)   # Passwort nicht (mehr) speichern
            elif pw:
                bnet.save_account(mail, pw)
            cfg = load_config()
            if tag:
                cfg.setdefault("battletags", {})[mail] = tag
            else:
                cfg.setdefault("battletags", {}).pop(mail, None)
            save_config(cfg)
            self.render_accounts()
            self.refresh_ranks()
            self._status(f"{mail} gespeichert.", OK)
        AccountDialog(self, save, email, load_config().get("battletags", {}).get(email, ""))

    def remove_account(self, email):
        from tkinter import messagebox
        if messagebox.askyesno("Entfernen", f"{email} und das gespeicherte Passwort entfernen?", parent=self):
            bnet.delete_account(email)
            cfg = load_config()
            for key in ("tags", "battletags"):
                cfg.get(key, {}).pop(email, None)
            save_config(cfg)
            self.render_accounts()

    # --- Einstellungen --------------------------------------------------------
    def _save_allow_game(self):
        cfg = load_config()
        cfg["allow_game"] = bool(self.allow_game.get())
        save_config(cfg)

    def _toggle_autostart(self):
        self._apply_option(shell.set_autostart, self.autostart, "Autostart")

    def _toggle_watch(self):
        self._apply_option(shell.set_watch, self.watch, "Start mit Battle.net")

    def _apply_option(self, setter, var, label):
        on = bool(var.get())
        try:
            setter(on)
            self._status(f"{label} {'aktiviert' if on else 'deaktiviert'}.", OK)
        except Exception as e:  # noqa
            var.set(not on)
            self._status(f"{label} konnte nicht geändert werden: {e}", ERR)

    # --- Wechsel --------------------------------------------------------------
    def switch(self, email):
        self._set_busy(True)
        started = time.time()

        def log(msg):
            self.after(0, self._status, msg, MUTED)

        def done(tag, err):
            self.after(0, self._switch_done, email, tag, err, time.time() - started)
        _in_background(lambda: bnet.switch(email, log, force=bool(self.allow_game.get())), done)

    def _switch_done(self, email, tag, err, secs):
        self._set_busy(False)
        if err:
            self._status(f"Fehler: {err}", ERR)
        else:
            cfg = load_config()
            if tag:
                cfg.setdefault("tags", {})[email] = tag
                if full := ranks.battletag_for(tag):
                    cfg.setdefault("battletags", {})[email] = full
                save_config(cfg)
            self._status(f"Eingeloggt als {tag or email} ({secs:.0f} s).", OK)
            self.refresh_ranks()
        self.refresh_state()

    def _set_busy(self, busy):
        self.busy = busy
        if busy:
            self.progress.pack(fill="x", pady=(0, 6), before=self.status)
            self.progress.start()
        else:
            self.progress.stop()
            self.progress.pack_forget()
        self.render_accounts()

    def _status(self, text, color=MUTED):
        self.status.configure(text=text, text_color=color)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if "--watch" in args:
        shell.watch()
        return
    shell.set_app_id()
    if not shell.single_instance():
        shell.bring_existing_to_front()
        return
    try:
        shell.ensure_start_menu_shortcut()
    except Exception:  # noqa (nur Komfort - Oberflaeche trotzdem starten)
        pass
    try:
        app = App(minimized="--minimized" in args)
    except ConfigError as e:
        from tkinter import messagebox
        messagebox.showerror(shell.APP_NAME, str(e))
        return
    app.mainloop()


if __name__ == "__main__":
    main()
