# Battle.net Account-Switcher

Kleines Windows-Programm, das in Battle.net zwischen mehreren Accounts wechselt:
ausloggen, E-Mail und Passwort eintragen, einloggen – per Klick. Zeigt optional die
Overwatch-Ränge der Accounts an (über die OverFast API).

## Voraussetzungen

- Windows 10/11 mit installiertem Battle.net (Standardpfad unter `Program Files (x86)`)
- Python 3.12 oder neuer von [python.org](https://www.python.org/downloads/)
  – bei der Installation **„Add python.exe to PATH“** anhaken

## Einrichtung (einmalig)

1. Repo herunterladen: `git clone https://github.com/JulianKrupp/OverwatchAccounts.git`
   oder auf GitHub **Code → Download ZIP** und entpacken.
2. Im Ordner **`setup.bat`** doppelklicken. Legt eine eigene Python-Umgebung (`.venv`)
   an und installiert die Pakete aus `requirements.txt`.
3. Starten mit **`BnetSwitcher.bat`**. Beim ersten Start wird ein Eintrag im Startmenü
   angelegt; darüber lässt sich das Programm auch an die Taskleiste anheften.

## Benutzung

- **+ Hinzufügen**: E-Mail, Passwort und optional BattleTag (`Name#1234`) eintragen.
- **Wechseln** auf einer Account-Karte loggt in diesen Account ein.
- **Passwort speichern** aus: Das Programm füllt nur die E-Mail aus, das Passwort tippst du selbst.
- Unter **Einstellungen**: mit Windows starten, automatisch öffnen, wenn Battle.net startet.

Nicht wechseln, während Overwatch läuft – der Logout wirft dich aus dem Spiel.

## Wo liegen meine Daten?

- **Passwörter** liegen in der Windows-Anmeldeinformationsverwaltung (Einträge `<email>@bnet_auto`),
  nicht im Programmordner. Jedes Programm, das unter deinem Windows-Konto läuft, kann sie lesen.
- **Accounts, BattleTags, Ränge** stehen in `bnet_auto_config.json` im Programmordner.
- `bnet_auto_config.json` und `bnet_profiles/` sind privat und per `.gitignore` ausgeschlossen –
  den Ordner nie als Ganzes zippen und weitergeben.

## Kommandozeile (optional)

```
.venv\Scripts\python.exe bnet_login.py status
.venv\Scripts\python.exe bnet_login.py add <email>
.venv\Scripts\python.exe bnet_login.py switch <email>
```

## Aktualisieren

Mit Git: `git pull`, danach `setup.bat` erneut ausführen (installiert neue Pakete nach).
Mit ZIP: neue ZIP entpacken und `bnet_auto_config.json` aus dem alten Ordner hinüberkopieren.
