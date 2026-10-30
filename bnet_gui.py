"""
Oberfläche fuer den Battle.net Account-Wechsel (customtkinter).

Start: BnetSwitcher.bat  oder  python bnet_gui.py
Die eigentliche Automatik steckt in bnet_login.py.
"""
from __future__ import annotations
import sys, threading, time
import tkinter as tk

sys.coinit_flags = 0  # COM als MTA, damit UIA-Objekte von allen Threads nutzbar sind
import comtypes  # noqa: E402
import customtkinter as ctk  # noqa: E402

import bnet_login as bnet
from bnet_auto import load_config, save_config

ACCENT, ACCENT_HOVER = "#148EFF", "#0F74D1"
OK, WARN, ERR, MUTED = "#3DD68C", "#F5B83D", "#FF5C5C", "#8A93A6"
CARD, CARD_ACTIVE = "#1E2330", "#1B2B40"
STATE_TEXT = {
    "not_running": ("Battle.net läuft nicht", MUTED),
    "hidden":      ("Battle.net läuft im Hintergrund", MUTED),
    "starting":    ("Battle.net startet ...", WARN),
    "login":       ("Nicht eingeloggt", WARN),
    "home":        ("Eingeloggt", OK),
}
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
    def __init__(self, master, on_save, email: str = ""):
        super().__init__(master)
        self.title("Account speichern")
        self.resizable(False, False)
        self.on_save = on_save
        self.configure(padx=20, pady=16)

        ctk.CTkLabel(self, text="E-Mail-Adresse", anchor="w").pack(fill="x")
        self.email = ctk.CTkEntry(self, width=300, placeholder_text="name@beispiel.de")
        self.email.pack(pady=(2, 10))
        if email:
            self.email.insert(0, email)
        ctk.CTkLabel(self, text="Passwort", anchor="w").pack(fill="x")
        self.pw = ctk.CTkEntry(self, width=300, show="•")
        self.pw.pack(pady=(2, 4))
        ctk.CTkLabel(self, text="Wird verschlüsselt im Windows-Anmeldeinformationsspeicher abgelegt.",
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
        (self.pw if self.email.get() else self.email).focus_set()

    def save(self):
        email, pw = self.email.get().strip().lower(), self.pw.get()
        if "@" not in email:
            self.error.configure(text="Bitte eine gültige E-Mail-Adresse eingeben.")
            return
        if not pw:
            self.error.configure(text="Bitte ein Passwort eingeben.")
            return
        self.on_save(email, pw)
        self.destroy()


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.title("Battle.net Account-Wechsel")
        self.geometry("440x600")
        self.minsize(400, 480)

        self.busy = False
        self.state_name = None
        self.current_tag = None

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
        ctk.CTkButton(head, text="↻", width=34, fg_color="transparent", hover_color="#2A3142",
                      font=ctk.CTkFont(size=16), command=self.refresh_state).pack(side="right", padx=10)

        # Accountliste
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(8, 0))
        ctk.CTkLabel(top, text="Accounts", font=ctk.CTkFont(size=13, weight="bold")).pack(side="left")
        ctk.CTkButton(top, text="+ Hinzufügen", width=110, height=28, fg_color=ACCENT,
                      hover_color=ACCENT_HOVER, command=self.add_account).pack(side="right")
        self.list = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.list.pack(fill="both", expand=True, padx=10, pady=6)

        # Fuss: Optionen, Fortschritt, Protokoll
        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=16, pady=(0, 14))
        self.allow_game = tk.BooleanVar(value=load_config().get("allow_game", True))
        ctk.CTkCheckBox(foot, text="Auch wechseln, wenn Overwatch läuft", variable=self.allow_game,
                        command=self._save_option, checkbox_width=18, checkbox_height=18).pack(anchor="w")
        self.progress = ctk.CTkProgressBar(foot, mode="indeterminate", height=4, progress_color=ACCENT)
        self.status = ctk.CTkLabel(foot, text="", anchor="w", text_color=MUTED, wraplength=400, justify="left")
        self.status.pack(fill="x", pady=(8, 0))

        self.render_accounts()
        self.refresh_state()
        self.after(REFRESH_MS, self._auto_refresh)

    # --- Zustand --------------------------------------------------------------
    def refresh_state(self):
        _in_background(lambda: (bnet.state(), bnet.current_account()),
                       lambda res, err: self.after(0, self._show_state, res, err))

    def _auto_refresh(self):
        if not self.busy:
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

    # --- Accounts -------------------------------------------------------------
    def render_accounts(self):
        for child in self.list.winfo_children():
            child.destroy()
        cfg = load_config()
        tags = cfg.get("tags", {})
        if not cfg["accounts"]:
            ctk.CTkLabel(self.list, text="Noch keine Accounts gespeichert.\nÜber \"+ Hinzufügen\" anlegen.",
                         text_color=MUTED, justify="center").pack(pady=40)
            return
        for email in cfg["accounts"]:
            tag = tags.get(email)
            active = bool(tag) and tag == self.current_tag
            card = ctk.CTkFrame(self.list, corner_radius=10, fg_color=CARD_ACTIVE if active else CARD,
                                border_width=1 if active else 0, border_color=ACCENT)
            card.pack(fill="x", padx=6, pady=4)
            text = ctk.CTkFrame(card, fg_color="transparent")
            text.pack(side="left", fill="x", expand=True, padx=14, pady=10)
            ctk.CTkLabel(text, text=tag or email.split("@")[0], anchor="w",
                         font=ctk.CTkFont(size=14, weight="bold")).pack(fill="x")
            ctk.CTkLabel(text, text=email, anchor="w", text_color=MUTED,
                         font=ctk.CTkFont(size=11)).pack(fill="x")

            menu_btn = ctk.CTkButton(card, text="⋯", width=30, fg_color="transparent", hover_color="#2A3142")
            menu_btn.configure(command=lambda e=email, b=menu_btn: self._account_menu(e, b))
            menu_btn.pack(side="right", padx=(0, 8))
            if active:
                ctk.CTkLabel(card, text="Aktiv", text_color=OK, width=90).pack(side="right", padx=4)
            else:
                ctk.CTkButton(card, text="Wechseln", width=90, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                              state="disabled" if self.busy else "normal",
                              command=lambda e=email: self.switch(e)).pack(side="right", padx=4)

    def _account_menu(self, email, button):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Passwort ändern", command=lambda: self.add_account(email))
        menu.add_command(label="Entfernen", command=lambda: self.remove_account(email))
        menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())

    def add_account(self, email: str = ""):
        def save(mail, pw):
            bnet.save_account(mail, pw)
            self.render_accounts()
            self._status(f"{mail} gespeichert.", OK)
        AccountDialog(self, save, email)

    def remove_account(self, email):
        from tkinter import messagebox
        if messagebox.askyesno("Entfernen", f"{email} und das gespeicherte Passwort entfernen?", parent=self):
            bnet.delete_account(email)
            cfg = load_config()
            cfg.get("tags", {}).pop(email, None)
            save_config(cfg)
            self.render_accounts()

    def _save_option(self):
        cfg = load_config()
        cfg["allow_game"] = bool(self.allow_game.get())
        save_config(cfg)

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
                save_config(cfg)
            self._status(f"Eingeloggt als {tag or email} ({secs:.0f} s).", OK)
        self.refresh_state()

    def _set_busy(self, busy):
        self.busy = busy
        if busy:
            self.progress.pack(fill="x", pady=(8, 0), before=self.status)
            self.progress.start()
        else:
            self.progress.stop()
            self.progress.pack_forget()
        self.render_accounts()

    def _status(self, text, color=MUTED):
        self.status.configure(text=text, text_color=color)


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
