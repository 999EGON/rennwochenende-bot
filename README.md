# 🏁 Rennwochenende-Bot für Discord

Postet jeden **Donnerstagabend** automatisch, welche Rennen am kommenden Wochenende
laufen – Formel 1, WEC, IMSA, GT World Challenge und 24h Nürburgring – mit allen Zeiten in **Berliner Zeit**.

- **Formel 1** wird automatisch geladen (Jolpica-API: Trainings, Sprint, Qualifying, Rennen).
  Solange die API ein Jahr noch nicht kennt, gelten die F1-Einträge aus `rennen.toml` (2027 ist
  eingetragen). Danach schaltet der Bot von selbst auf die API um, doppelt kommt nichts.
- **FIA WEC** wird automatisch von fiawec.com geladen (alle Sessions inkl. Hyperpole).
  Solange die WEC noch keine Uhrzeiten veröffentlicht hat, steht in der Übersicht
  „Zeit folgt“ und es kommt (noch) keine Erinnerung.
- **IMSA, GT World Challenge, 24h Nürburgring** trägst du in `rennen.toml` ein. Für diese Serien gibt
  es keine freie, zuverlässige Schnittstelle. Du kannst die Zeiten einfach in Ortszeit
  der Strecke eintragen, der Bot rechnet sie selbst um.

Zusätzlich kommt **für jede einzelne Session** (FP1, FP2, FP3, Qualifying, Sprint, Rennen –
und alle Sessions aus `rennen.toml`) eine eigene Erinnerung, standardmäßig etwa **30 Minuten
vor dem Start**.

Läuft kostenlos über GitHub Actions – kein eigener Server nötig.

## Einrichtung (ca. 10 Minuten)

### 1. Discord-Webhook anlegen
1. In Discord: Rechtsklick auf den Kanal → **Kanal bearbeiten** → **Integrationen** → **Webhooks**
2. **Neuer Webhook** → Name z. B. „Rennwochenende“, optional ein Bild
3. **Webhook-URL kopieren** (diese URL geheim halten!)

### 2. Auf GitHub hochladen
1. Auf github.com ein neues Repository anlegen (darf privat sein)
2. Alle Dateien aus diesem Ordner hochladen – **inklusive** des Ordners `.github/workflows`
3. Im Repository: **Settings** → **Secrets and variables** → **Actions** → **New repository secret**
   - Name: `DISCORD_WEBHOOK_URL`
   - Wert: die kopierte Webhook-URL

### 3. Testen
Im Repository: **Actions** → **Rennwochenende posten** → **Run workflow**.
Nach ein paar Sekunden sollte die Nachricht im Discord-Kanal erscheinen.

Ab dann läuft es jeden Donnerstag um 18:00 Uhr (Winterzeit) bzw. 19:00 Uhr (Sommerzeit).

## Rolle pingen (optional)

Bei jeder Session-Erinnerung wird eine bestimmte Rolle gepingt, z. B. `@Rennfans`.
Es wird **nur diese eine Rolle** erwähnt, niemals @everyone oder @here.

1. **Rollen-ID kopieren:** In Discord **Einstellungen → Erweitert → Entwicklermodus** einschalten.
   Dann **Servereinstellungen → Rollen**, Rechtsklick auf die Rolle → **Rollen-ID kopieren**.
2. **Rolle pingbar machen:** In den Einstellungen der Rolle
   **„Erlaube jedem, @mention für diese Rolle zu nutzen“** einschalten. Ohne diese Option
   zeigt Discord den Namen zwar an, schickt aber keine Benachrichtigung.
3. **Variable anlegen:** Auf GitHub unter **Settings → Secrets and variables → Actions →
   Variables** eine neue Repository-Variable `DISCORD_ROLLEN_ID` mit der kopierten Zahl anlegen
   (die Rollen-ID ist nicht geheim, deshalb Variable statt Secret).

### Pings nur in einem bestimmten Kanal
Ein Webhook schreibt immer nur in genau einen Kanal. Gepingt wird also nur dort, wo der
Webhook hingehört.

- **Alles in einem Kanal:** nichts weiter tun.
- **Erinnerungen mit Ping in einem eigenen Kanal** (z. B. `#session-alarm`), Übersicht
  weiter ohne Ping im normalen Kanal: In dem gewünschten Kanal einen zweiten Webhook anlegen
  und dessen URL als Secret `ERINNERUNGEN_WEBHOOK_URL` speichern.

Die Rolle zusätzlich bei der **Wochenübersicht** pingen: In `rennwochenende.yml` das `#` vor der
Zeile `DISCORD_ROLLEN_ID` entfernen.

## Einstellungen
**Wochenübersicht** – in `.github/workflows/rennwochenende.yml`:

| Variable | Bedeutung |
|---|---|
| `F1_TRAININGS: "nein"` | Blendet die freien Trainings (F1 + WEC) in der Übersicht aus |
| `LEERES_WOCHENENDE_POSTEN: "nein"` | An rennfreien Wochenenden wird nichts gepostet |
| `WEC_AUTOMATISCH: "nein"` | WEC nicht automatisch laden (dann selbst in `rennen.toml` pflegen) |
| `cron: "7 17 * * 4"` | Zeitpunkt (UTC). `4` = Donnerstag, `5` = Freitag |

**Session-Erinnerungen** – in `.github/workflows/session-erinnerungen.yml`:

| Variable | Bedeutung |
|---|---|
| `VORLAUF_MINUTEN: "30"` | Wie viele Minuten vor dem Start erinnert wird |

Der Bot prüft jeden Tag alle 15 Minuten (jeweils zur Minute :07/:22/:37/:52, weil GitHub
Läufe zur vollen Stunde oft verspätet), welche Session in den nächsten 80 Minuten startet,
und wartet im Lauf bis 30 Minuten vor dem Start. Fällt ein Lauf aus, wird bis 60 Minuten nach
dem Start noch nachträglich erinnert („Läuft bereits“). Fällt eine Quelle aus (z. B. fiawec.com),
laufen die anderen Serien trotzdem weiter. In `gepostet.json` merkt er sich, was schon
verschickt wurde, damit nichts doppelt kommt – diese Datei legt er selbst an.

**Automatisch löschen:** Jede Erinnerung wird 60 Minuten nach dem (geschätzten) Ende ihrer
Session wieder gelöscht, die Wochenübersicht vom Donnerstag erst 60 Minuten nach dem Ende der
letzten Session des Wochenendes. Gelöscht wird beim nächsten Lauf danach, durch die stündlichen
GitHub-Läufe also oft etwas später. Die Dauer schätzt der Bot (F1: Training 60, Qualifying 60,
Rennen 120 min; WEC/IMSA/GTWC: Qualifying 20, Hyperpole 15, Training 90 min, Rennen laut Name,
z. B. „6 Stunden“). Abschalten mit `LOESCHEN: "nein"`, Abstand ändern mit `LOESCHEN_NACH_MINUTEN`.
Welche Nachrichten noch gelöscht werden, steht in `loeschen.json` und `uebersicht.json`.

Kosten: Bei einem **öffentlichen** Repository sind GitHub Actions unbegrenzt kostenlos
(die Webhook-URL bleibt trotzdem geheim, sie liegt in den Secrets). Bei einem **privaten**
Repository würde der tägliche Lauf das kostenlose Kontingent von 2.000 Minuten pro Monat
voraussichtlich überschreiten.

### Zweiter Auslöser (empfohlen)
GitHub garantiert geplante Läufe nicht: Am 06.12.2026 kam von 05:16 bis nach dem Rennstart
gar kein Lauf, die Rennerinnerung fiel aus. Deshalb startet zusätzlich ein externer Dienst
([cron-job.org](https://cron-job.org), kostenlos) den Workflow alle 15 Minuten. Kommen beide
Auslöser, stört das nicht: `gepostet.json` verhindert doppelte Nachrichten.

1. **Token anlegen:** GitHub → Settings → Developer settings → **Fine-grained personal access
   tokens** → Generate new token. Name z. B. „rennwochenende-ausloeser“, Ablauf z. B. 1 Jahr,
   *Repository access*: **Only select repositories** → nur dieses Repo,
   *Permissions → Repository → Actions*: **Read and write**. Sonst nichts. Token kopieren.
   Der Token kann nur Workflows dieses einen Repos starten, nicht den Code ändern.
2. **Cronjob anlegen** bei cron-job.org (kostenloses Konto) → *Create cronjob*:
   - URL: `https://api.github.com/repos/999EGON/rennwochenende-bot/actions/workflows/session-erinnerungen.yml/dispatches`
   - Zeitplan: alle 15 Minuten (Minuten 0, 15, 30, 45)
   - *Advanced* → Request method **POST**, Request body: `{"ref":"main"}`
   - Headers:
     - `Accept`: `application/vnd.github+json`
     - `Authorization`: `Bearer <dein Token>`
     - `X-GitHub-Api-Version`: `2022-11-28`
     - `User-Agent`: `rennwochenende-ausloeser`
   - Speichern und *Test run*: Antwort **204** = alles richtig. Im Repo unter Actions erscheint
     ein Lauf mit dem Auslöser „workflow_dispatch“.
3. **Vor Ablauf des Tokens** einen neuen anlegen und im Cronjob ersetzen (GitHub schickt vorher
   eine Mail).

## Rennen eintragen (`rennen.toml`)
```toml
[[rennen]]
serie    = "IMSA"
name     = "24 Stunden von Daytona"
strecke  = "Daytona International Speedway"
zeitzone = "America/New_York"
sessions = [
  { name = "Rennen (24 h)", start = "2027-01-23 13:40" },
  # optional: Dauer in Minuten, damit die Erinnerung zur richtigen Zeit gelöscht wird
  # { name = "Qualifying", start = "2027-01-22 15:20", dauer = 15 },
]
```
Am einfachsten trägst du einmal zu Saisonbeginn alle Rennen ein, sobald die offiziellen
Zeitpläne da sind. Die Datei kannst du direkt auf GitHub im Browser bearbeiten.

## Lokal ausprobieren
```bash
python bot.py --dry-run                     # zeigt die Nachricht, ohne zu posten
python bot.py --dry-run --datum 2026-11-19  # für ein anderes Wochenende
python bot.py --erinnerungen --dry-run --jetzt "2026-11-07 11:40"   # Erinnerung testen
```
Benötigt Python 3.11 oder neuer, keine weiteren Pakete.
