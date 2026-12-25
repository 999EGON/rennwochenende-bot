#!/usr/bin/env python3
"""
Rennwochenende-Bot für Discord
------------------------------
1. Wochenübersicht: postet die Rennen des kommenden Wochenendes (Fr–So).
2. Session-Erinnerungen: postet für JEDE Session (FP1, FP2, FP3, Qualifying,
   Sprint, Rennen …) eine eigene Nachricht kurz vor dem Start.

Alle Uhrzeiten in Berliner Zeit.

- Formel 1: wird automatisch über die freie Jolpica-F1-API geladen (Ersatz: rennen.toml).
- FIA WEC: wird automatisch von fiawec.com geladen (strukturierte Daten der Rennseiten).
- IMSA, GT World Challenge, 24h Nürburgring: kommen aus der Datei rennen.toml.

Benötigt nur Python 3.11+ (keine zusätzlichen Pakete).

Aufruf:
    python bot.py                         # Wochenübersicht posten
    python bot.py --erinnerungen          # Erinnerungen für bald startende Sessions posten
    python bot.py --dry-run               # nur anzeigen, nichts senden
    python bot.py --datum 2026-11-05      # Übersicht für ein anderes Wochenende
    python bot.py --erinnerungen --jetzt "2026-11-07 11:40" --dry-run   # Erinnerung testen
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import sys
import time as zeit
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")
UTC = ZoneInfo("UTC")
HIER = Path(__file__).resolve().parent
STATUS_DATEI = HIER / "gepostet.json"
LOESCH_DATEI = HIER / "loeschen.json"        # vom Erinnerungs-Lauf: welche Nachrichten wann weg sollen
UEBERSICHT_DATEI = HIER / "uebersicht.json"  # vom Übersichts-Lauf: ID der letzten Wochenübersicht

WOCHENTAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
          "August", "September", "Oktober", "November", "Dezember"]

# Anzeige-Infos pro Serie (Name, Emoji, Farbe des Discord-Embeds)
SERIEN = {
    "F1":   {"name": "Formel 1",           "emoji": "🏎️", "farbe": 0xE10600},
    "WEC":  {"name": "FIA WEC",            "emoji": "🏆", "farbe": 0x00A3E0},
    "IMSA": {"name": "IMSA",               "emoji": "🇺🇸", "farbe": 0x1B365D},
    "GTWC": {"name": "GT World Challenge", "emoji": "🏁", "farbe": 0xF5A800},
    "24H":  {"name": "24h-Rennen",         "emoji": "🌙", "farbe": 0x2E7D32},
}

# F1-Sessions aus der API -> Anzeigename, ist_training
F1_SESSIONS = [
    ("FirstPractice",    "FP1",               True),
    ("SecondPractice",   "FP2",               True),
    ("ThirdPractice",    "FP3",               True),
    ("SprintQualifying", "Sprint-Qualifying", False),
    ("SprintShootout",   "Sprint-Qualifying", False),
    ("Sprint",           "Sprint",            False),
    ("Qualifying",       "Qualifying",        False),
]


# Geschätzte Dauer der Sessions (Minuten), um das Ende zu berechnen. Erinnerungen werden
# LOESCHEN_NACH_MINUTEN nach dem Ende gelöscht. In rennen.toml kann pro Session "dauer" stehen.
F1_DAUER = {"FP1": 60, "FP2": 60, "FP3": 60, "Sprint-Qualifying": 45, "Sprint": 60,
            "Qualifying": 60, "Rennen": 120}
ANDERE_DAUER = [             # andere Serien: (Muster im Session-Namen, Minuten)
    (r"(?i)hyperpole", 15),
    (r"(?i)quali", 20),
    (r"(?i)warm", 15),
    (r"(?i)^(fp|training|practice)", 90),
]
STANDARD_DAUER = 60          # alles andere
STANDARD_RENNDAUER = 180     # Rennen ohne Stundenangabe im Namen


USER_AGENT = "rennwochenende-bot/1.2 (Discord-Webhook-Skript)"
WEC_BASIS = "https://www.fiawec.com"

# fiawec.com gibt alle Zeiten in ORTSZEIT der Strecke an, stempelt sie aber immer mit dem
# europäischen Offset (z. B. Fuji "11:00+02:00", gemeint ist 11:00 in Japan). Deshalb zählt nur
# die Uhrzeit, die Zeitzone kommt aus dem Land der Strecke ("Fuji, JPN").
WEC_ZEITZONEN = {
    "QAT": "Asia/Qatar", "BHR": "Asia/Bahrain", "JPN": "Asia/Tokyo", "BRA": "America/Sao_Paulo",
    "USA": "America/Chicago",  # Austin; für andere US-Strecken hier anpassen
    "GBR": "Europe/London", "FRA": "Europe/Paris", "BEL": "Europe/Brussels",
    "ITA": "Europe/Rome", "DEU": "Europe/Berlin", "GER": "Europe/Berlin",
    "PRT": "Europe/Lisbon", "POR": "Europe/Lisbon", "ESP": "Europe/Madrid",
}

# WEC-Session-Namen (englisch von fiawec.com) -> deutsch
WEC_UEBERSETZUNG = [
    (r"^Free Practice (\d+)$", r"FP\1"),
    (r"^Race$", "Rennen"),
    (r"^Warm-up$", "Warm-up"),
]


@dataclass
class Session:
    name: str
    start: datetime          # immer in Berliner Zeit
    training: bool = False
    bestaetigt: bool = True  # False = Uhrzeit vom Veranstalter noch nicht veröffentlicht
    dauer: int | None = None  # Minuten; None = aus Serie/Name schätzen (siehe session_ende)


@dataclass
class Event:
    serie: str
    name: str
    strecke: str = ""
    sessions: list[Session] = field(default_factory=list)
    aus_datei: bool = False  # True = aus rennen.toml (siehe f1_quelle_waehlen)

    @property
    def erster_start(self) -> datetime:
        return min(s.start for s in self.sessions)


def ja(wert: str | None, standard: bool) -> bool:
    if wert is None:
        return standard
    return wert.strip().lower() in ("1", "ja", "true", "yes")


# ---------------------------------------------------------------------------
# Datenquellen
# ---------------------------------------------------------------------------
def _http_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", errors="replace")


def _http_json(url: str) -> dict:
    return json.loads(_http_text(url))


def _f1_session(name: str, d: str, t: str | None, training: bool = False) -> Session:
    """F1-Session aus Datum + Uhrzeit (UTC). Fehlt die Uhrzeit, ist sie noch nicht bestätigt."""
    if not t:
        return Session(name, datetime.combine(date.fromisoformat(d), time(12, 0), BERLIN),
                       training, bestaetigt=False)
    start = datetime.fromisoformat(f"{d}T{t.replace('Z', '')}").replace(tzinfo=UTC)
    return Session(name, start.astimezone(BERLIN), training)


def f1_events(jahre: set[int]) -> list[Event]:
    """Alle F1-Wochenenden der angegebenen Jahre mit allen Sessions."""
    events: list[Event] = []
    for jahr in sorted(jahre):
        url = f"https://api.jolpi.ca/ergast/f1/{jahr}/races/?limit=100"
        try:
            rennen = _http_json(url)["MRData"]["RaceTable"]["Races"]
        except (OSError, http.client.HTTPException, KeyError, ValueError) as e:
            print(f"⚠️  F1-Kalender {jahr} konnte nicht geladen werden: {e}", file=sys.stderr)
            continue
        for r in rennen:
            sessions = []
            for feld, anzeige, ist_training in F1_SESSIONS:
                if feld in r:
                    s = r[feld]
                    sessions.append(_f1_session(anzeige, s["date"], s.get("time"), ist_training))
            sessions.append(_f1_session("Rennen", r["date"], r.get("time")))
            strecke = r.get("Circuit", {}).get("circuitName", "")
            events.append(Event("F1", r["raceName"].replace("Grand Prix", "GP"), strecke, sessions))
    return events


def _wec_session_name(roh: str, eventname: str) -> str:
    """'Qualifying - HYPERCAR - 6 Hours of Monza' -> 'Qualifying Hypercar'."""
    teile = [t.strip() for t in roh.split(" - ")]
    if teile and teile[-1] == eventname:
        teile = teile[:-1]
    if not teile:
        return roh
    haupt = teile[0]
    for muster, ersatz in WEC_UEBERSETZUNG:
        haupt = re.sub(muster, ersatz, haupt)
    klassen = [k.replace("HYPERCAR", "Hypercar") for k in teile[1:]]
    return " ".join([haupt, *klassen])


def _wec_eventname_deutsch(name: str) -> str:
    """'6 Hours of Monza' -> '6 Stunden von Monza'."""
    name = re.sub(r"(\d+) Hours of ", r"\1 Stunden von ", name)
    return name


def _wec_zeitzone(adresse: str, slug: str) -> ZoneInfo | None:
    """'Fuji, JPN' -> Asia/Tokyo. None = Land unbekannt."""
    land = str(adresse).rsplit(",", 1)[-1].strip().upper()
    if land not in WEC_ZEITZONEN:
        print(f"⚠️  WEC {slug}: Zeitzone für '{land}' unbekannt – bitte in WEC_ZEITZONEN ergänzen. "
              f"Zeiten gelten bis dahin als unbestätigt.", file=sys.stderr)
        return None
    return ZoneInfo(WEC_ZEITZONEN[land])


def wec_events(jahre: set[int]) -> list[Event]:
    """WEC-Rennen der angegebenen Jahre automatisch von fiawec.com.

    Jede Rennseite enthält strukturierte Daten (schema.org SportsEvent) mit allen Sessions.
    Solange der Zeitplan nicht veröffentlicht ist, stehen dort Platzhalter (mehrere Sessions
    exakt um 00:00 bzw. 12:00) – diese Sessions werden als unbestätigt markiert.
    """
    try:
        startseite = _http_text(f"{WEC_BASIS}/en/")
    except (OSError, http.client.HTTPException) as e:
        print(f"⚠️  WEC-Kalender konnte nicht geladen werden: {e}", file=sys.stderr)
        return []

    slugs = sorted({m for m in re.findall(r"/en/race/([a-z0-9\-]+-(\d{4}))", startseite)
                    if int(m[1]) in jahre and "prologue" not in m[0]})
    events: list[Event] = []
    for slug, _ in slugs:
        try:
            seite = _http_text(f"{WEC_BASIS}/en/race/{slug}")
            daten = None
            for block in re.findall(r'(?s)<script type="application/ld\+json">(.*?)</script>', seite):
                kandidat = json.loads(block)
                if isinstance(kandidat, dict) and kandidat.get("@type") == "SportsEvent" and kandidat.get("subEvent"):
                    daten = kandidat
                    break
            if daten is None:
                continue
            eventname = re.sub(r"^WEC\s+|\s+\d{4}$", "", daten["name"]).strip()
            ort = daten.get("location") or {}
            tz = _wec_zeitzone(ort.get("address", ""), slug)
            roh = []
            for sub in daten["subEvent"]:
                if "Cancelled" in sub.get("eventStatus", ""):
                    continue
                start = datetime.fromisoformat(sub["startDate"])
                if tz:  # Uhrzeit ist Ortszeit, der Offset der Quelle ist falsch
                    start = start.replace(tzinfo=tz)
                roh.append((_wec_session_name(sub["name"], eventname), start))
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as e:
            print(f"⚠️  WEC-Rennen {slug} konnte nicht gelesen werden: {e}", file=sys.stderr)
            continue

        # Platzhalter erkennen: gleiche Uhrzeit 00:00/12:00 bei mehreren Sessions
        haeufigkeit: dict[time, int] = {}
        for _, start in roh:
            haeufigkeit[start.time()] = haeufigkeit.get(start.time(), 0) + 1
        sessions = []
        for name, start in roh:
            uhr = start.time()
            platzhalter = uhr in (time(0, 0), time(12, 0)) and haeufigkeit.get(uhr, 0) > 1
            # Platzhalter behalten ihren Kalendertag, statt durch die Umrechnung zu verrutschen
            berlin = (datetime.combine(start.date(), time(12, 0), BERLIN) if platzhalter
                      else start.astimezone(BERLIN))
            sessions.append(Session(name, berlin,
                                    training=name.startswith(("FP", "Warm-up")),
                                    bestaetigt=not platzhalter and tz is not None))
        if sessions:
            strecke = daten.get("location", {}).get("name", "")
            events.append(Event("WEC", _wec_eventname_deutsch(eventname), strecke, sessions))
    return events


def datei_events(pfad: Path) -> list[Event]:
    """Alle Einträge aus rennen.toml."""
    if not pfad.exists():
        print(f"⚠️  {pfad.name} nicht gefunden – nur F1 wird geprüft.", file=sys.stderr)
        return []
    with pfad.open("rb") as f:
        daten = tomllib.load(f)

    events = []
    for eintrag in daten.get("rennen", []):
        tz = ZoneInfo(eintrag.get("zeitzone", "Europe/Berlin"))
        sessions = []
        for s in eintrag.get("sessions", []):
            if len(s["start"].strip()) == 10:
                # Nur Datum ("JJJJ-MM-TT"): Uhrzeit noch nicht veröffentlicht
                tag = date.fromisoformat(s["start"].strip())
                sessions.append(Session(s["name"], datetime.combine(tag, time(12, 0), BERLIN),
                                        bestaetigt=False))
                continue
            lokal = datetime.strptime(s["start"], "%Y-%m-%d %H:%M").replace(tzinfo=tz)
            dauer = int(s["dauer"]) if "dauer" in s else None
            sessions.append(Session(s["name"], lokal.astimezone(BERLIN),
                                    training=s["name"].startswith("FP"), dauer=dauer))
        if not sessions and "datum_bis" in eintrag:
            # Nur Termin des Wochenendes bekannt, noch kein Zeitplan
            von = date.fromisoformat(str(eintrag.get("datum_von", eintrag["datum_bis"])))
            bis = date.fromisoformat(str(eintrag["datum_bis"]))
            text = f"Wochenende {von:%d.%m.}–{bis:%d.%m.}, Zeitplan folgt"
            sessions.append(Session(text, datetime.combine(bis, time(12, 0), BERLIN),
                                    bestaetigt=False))
        if not sessions:
            continue
        events.append(Event(eintrag["serie"].upper(), eintrag["name"],
                            eintrag.get("strecke", ""), sessions, aus_datei=True))
    return events


def f1_quelle_waehlen(events: list[Event]) -> list[Event]:
    """F1 kann aus der API und (als Ersatz) aus rennen.toml kommen. Pro Jahr gilt nur eine Quelle:
    die API, sobald dort alle Uhrzeiten stehen, sonst die Datei."""
    def jahr(e: Event) -> int:
        return max(s.start for s in e.sessions).year

    datei_jahre = {jahr(e) for e in events if e.serie == "F1" and e.aus_datei}
    api = [e for e in events if e.serie == "F1" and not e.aus_datei]
    api_jahre = {jahr(e) for e in api}
    unvollstaendig = {jahr(e) for e in api if not all(s.bestaetigt for s in e.sessions)}
    datei_gilt = {j for j in datei_jahre if j not in api_jahre or j in unvollstaendig}
    return [e for e in events if e.serie != "F1" or e.aus_datei == (jahr(e) in datei_gilt)]


def alle_events(von: datetime, bis: datetime, datei: Path) -> list[Event]:
    """Alle Quellen laden. Fällt eine Quelle aus, laufen die anderen trotzdem weiter."""
    jahre = {von.year, bis.year}
    quellen = [("F1", lambda: f1_events(jahre)), (datei.name, lambda: datei_events(datei))]
    if ja(os.getenv("WEC_AUTOMATISCH"), True):
        quellen.append(("WEC", lambda: wec_events(jahre)))
    events: list[Event] = []
    for name, laden in quellen:
        try:
            events += laden()
        except Exception as e:  # bewusst breit: eine kaputte Quelle darf die anderen nicht stoppen
            print(f"⚠️  Quelle {name} übersprungen ({type(e).__name__}: {e})", file=sys.stderr)
    return f1_quelle_waehlen(events)


def filtern(events: list[Event], von: datetime, bis: datetime,
            mit_trainings: bool = True) -> list[Event]:
    """Nur Sessions im Zeitfenster [von, bis); Events ohne passende Session fallen weg."""
    ergebnis = []
    for e in events:
        sessions = [s for s in e.sessions
                    if von <= s.start < bis and (mit_trainings or not s.training)]
        if sessions:
            ergebnis.append(Event(e.serie, e.name, e.strecke, sessions))
    return ergebnis


def tage_filtern(events: list[Event], von: datetime, bis: datetime,
                 mit_trainings: bool = True) -> list[Event]:
    """Wie filtern(), aber unbestätigte Sessions zählen nach Kalendertag (Uhrzeit ist Platzhalter)."""
    ergebnis = []
    for e in events:
        sessions = []
        for s in e.sessions:
            if not (mit_trainings or not s.training):
                continue
            if s.bestaetigt:
                if von <= s.start < bis:
                    sessions.append(s)
            elif von.date() <= s.start.date() < bis.date():
                sessions.append(s)
        if sessions:
            ergebnis.append(Event(e.serie, e.name, e.strecke, sessions))
    return ergebnis


# ---------------------------------------------------------------------------
# Formatierung
# ---------------------------------------------------------------------------
def session_ende(e: Event, s: Session) -> datetime:
    """Geschätztes Ende einer Session (Start + Dauer)."""
    if s.dauer is not None:
        minuten = s.dauer
    elif e.serie == "F1":
        minuten = F1_DAUER.get(s.name, STANDARD_DAUER)
    elif re.match(r"(?i)(rennen|race)\b", s.name):
        # "6 Stunden von Monza", "24 Hours of Le Mans", "Rolex 24 At Daytona", "8h Bahrain"
        stunden = re.search(r"(?i)(\d+)\s*(?:stunden|hours|h\b)|rolex\s+(24)", e.name)
        minuten = int(stunden.group(1) or stunden.group(2)) * 60 if stunden else STANDARD_RENNDAUER
    else:
        minuten = next((m for muster, m in ANDERE_DAUER if re.search(muster, s.name)),
                       STANDARD_DAUER)
    return s.start + timedelta(minutes=minuten)


def serien_info(serie: str) -> dict:
    return SERIEN.get(serie, {"name": serie, "emoji": "🏁", "farbe": 0x888888})


def wochenende(heute: date) -> tuple[datetime, datetime]:
    """Freitag 00:00 bis Montag 00:00 (Berliner Zeit) des aktuellen/nächsten Wochenendes."""
    wd = heute.weekday()  # Mo=0 ... So=6
    freitag = heute - timedelta(days=wd - 4) if wd >= 4 else heute + timedelta(days=4 - wd)
    start = datetime.combine(freitag, time(0, 0), BERLIN)
    return start, start + timedelta(days=3)


def zeitraum_text(start: datetime) -> str:
    fr, so = start.date(), start.date() + timedelta(days=2)
    if fr.month == so.month:
        return f"{fr.day}.–{so.day}. {MONATE[so.month - 1]} {so.year}"
    return f"{fr.day}. {MONATE[fr.month - 1]} – {so.day}. {MONATE[so.month - 1]} {so.year}"


def session_zeile(s: Session) -> str:
    tag = WOCHENTAGE[s.start.weekday()]
    fett = s.name.startswith("Rennen") or s.name == "Sprint"
    name = f"**{s.name}**" if fett else s.name
    if not s.bestaetigt and "Zeitplan folgt" in s.name:
        return f"🗓️ {s.name}"
    if not s.bestaetigt:
        return f"`{tag} {s.start:%d.%m.} · --:--` {name} *(Zeit folgt)*"
    return f"`{tag} {s.start:%d.%m.} · {s.start:%H:%M}` {name}"


def uebersicht(events: list[Event], start: datetime, leer_posten: bool) -> dict | None:
    kopf = f"## 🏁 Rennwochenende {zeitraum_text(start)}\n*Alle Zeiten in Berliner Zeit*"
    if not events:
        if not leer_posten:
            return None
        return {"content": f"{kopf}\n\nDieses Wochenende stehen keine Rennen in F1, WEC, IMSA "
                           f"oder GT World Challenge an. 😴"}

    events.sort(key=lambda e: e.erster_start)
    embeds = []
    for e in events[:10]:  # Discord erlaubt max. 10 Embeds pro Nachricht
        info = serien_info(e.serie)
        beschreibung = "\n".join(session_zeile(s) for s in sorted(e.sessions, key=lambda s: s.start))
        if e.strecke:
            beschreibung = f"📍 {e.strecke}\n{beschreibung}"
        embeds.append({
            "title": f"{info['emoji']} {info['name']} – {e.name}",
            "description": beschreibung,
            "color": info["farbe"],
        })
    return {"content": kopf, "embeds": embeds}


def erinnerung(e: Event, s: Session, laeuft_bereits: bool = False) -> dict:
    info = serien_info(e.serie)
    unix = int(s.start.timestamp())
    tag = WOCHENTAGE[s.start.weekday()]
    zeilen = [
        f"🕒 **{tag} {s.start:%d.%m.} · {s.start:%H:%M} Uhr** (Berliner Zeit)",
        # Discord zeigt das als „in 30 Minuten“ bzw. „vor 20 Minuten“ an
        f"🟢 **Läuft bereits** – gestartet <t:{unix}:R>" if laeuft_bereits
        else f"⏳ Start <t:{unix}:R>",
    ]
    if e.strecke:
        zeilen.append(f"📍 {e.strecke}")
    return {
        "embeds": [{
            "title": f"{info['emoji']} {info['name']} – {e.name}: {s.name}",
            "description": "\n".join(zeilen),
            "color": info["farbe"],
        }]
    }


# ---------------------------------------------------------------------------
# Discord
# ---------------------------------------------------------------------------
def senden(webhook: str, payload: dict, versuche: int = 4) -> dict:
    """Postet an den Webhook. ?wait=true sorgt dafür, dass Discord Fehler zurückmeldet.
    Bei Rate-Limit (429) oder Serverfehlern (5xx) wird mit Pause erneut versucht.
    Rückgabe: die gepostete Nachricht (u. a. mit "id"), damit sie später gelöscht werden kann."""
    url = webhook + ("&" if "?" in webhook else "?") + "wait=true"
    return _discord_anfrage(url, "POST", json.dumps(payload).encode(), versuche)


def nachricht_loeschen(webhook: str, nachricht_id: str) -> None:
    """Löscht eine vom Webhook gepostete Nachricht. Schon gelöscht (404) zählt als erledigt."""
    basis, _, abfrage = webhook.partition("?")
    url = f"{basis.rstrip('/')}/messages/{nachricht_id}" + (f"?{abfrage}" if abfrage else "")
    try:
        _discord_anfrage(url, "DELETE", None)
    except RuntimeError as e:
        if "Status 404" not in str(e):
            raise


def _discord_anfrage(url: str, methode: str, daten: bytes | None, versuche: int = 4) -> dict:
    for versuch in range(1, versuche + 1):
        req = urllib.request.Request(
            url, data=daten, method=methode,
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as antwort:
                text = antwort.read().decode("utf-8", errors="replace")
                return json.loads(text) if text.strip() else {}
        except urllib.error.HTTPError as e:
            if versuch < versuche and (e.code == 429 or e.code >= 500):
                pause = 2.0 * versuch
                try:
                    pause = max(pause, float(e.headers.get("Retry-After", 0)))
                except ValueError:
                    pass
                print(f"⚠️  Discord {e.code}, neuer Versuch in {pause:.0f} s …", file=sys.stderr)
                zeit.sleep(min(pause, 60))
                continue
            text = e.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"Discord antwortete mit Status {e.code}: {text}") from None


def webhook_url(*namen: str) -> str:
    """Erste gesetzte Webhook-URL aus den angegebenen Umgebungsvariablen."""
    for name in (*namen, "DISCORD_WEBHOOK_URL"):
        url = (os.getenv(name) or "").strip()
        if url:
            return url
    print("❌ DISCORD_WEBHOOK_URL ist nicht gesetzt.", file=sys.stderr)
    sys.exit(1)


def webhook_name(*namen: str) -> str:
    """Name der Umgebungsvariable, deren Webhook webhook_url(*namen) benutzen würde."""
    for name in namen:
        if (os.getenv(name) or "").strip():
            return name
    return "DISCORD_WEBHOOK_URL"


def rollen_id() -> str | None:
    """Rollen-ID aus DISCORD_ROLLEN_ID (leer = niemand wird gepingt)."""
    wert = (os.getenv("DISCORD_ROLLEN_ID") or "").strip().removeprefix("<@&").removesuffix(">")
    if not wert:
        return None
    if not wert.isdigit():
        print(f"⚠️  DISCORD_ROLLEN_ID '{wert}' ist keine gültige ID – es wird nicht gepingt.",
              file=sys.stderr)
        return None
    return wert


def mit_ping(payload: dict, rolle: str | None) -> dict:
    """Setzt den Rollen-Ping vor die Nachricht und erlaubt NUR diese eine Erwähnung."""
    if rolle:
        alt = payload.get("content", "")
        payload["content"] = f"<@&{rolle}>" + (f"\n{alt}" if alt else "")
        payload["allowed_mentions"] = {"parse": [], "roles": [rolle]}
    else:
        payload["allowed_mentions"] = {"parse": []}  # sicherstellen, dass niemand gepingt wird
    return payload


# ---------------------------------------------------------------------------
# Modi
# ---------------------------------------------------------------------------
def modus_uebersicht(args) -> int:
    heute = date.fromisoformat(args.datum) if args.datum else datetime.now(BERLIN).date()
    start, ende = wochenende(heute)
    mit_trainings = ja(os.getenv("F1_TRAININGS"), False)
    leer_posten = ja(os.getenv("LEERES_WOCHENENDE_POSTEN"), True)

    events = tage_filtern(alle_events(start, ende, Path(args.datei)), start, ende, mit_trainings)
    payload = uebersicht(events, start, leer_posten)

    if payload is None:
        print("Keine Rennen an diesem Wochenende – nichts gepostet.")
        return 0
    payload = mit_ping(payload, rollen_id())
    if args.dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    antwort = senden(webhook_url(), payload)
    # Erst nach dem Rennwochenende löschen: Ende der letzten Session + LOESCHEN_NACH_MINUTEN,
    # bei einem rennfreien Wochenende am Montag um 00:00.
    enden = [session_ende(e, s) for e in events for s in e.sessions]
    loeschen_ab = (max(enden) + loeschen_nach()) if enden else ende
    if antwort.get("id"):
        UEBERSICHT_DATEI.write_text(json.dumps(
            {"id": str(antwort["id"]), "loeschen_ab": loeschen_ab.isoformat()},
            ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"✅ Wochenübersicht mit {len(events)} Event(s) gepostet "
          f"(wird gelöscht ab {loeschen_ab:%d.%m. %H:%M}).")
    return 0


def status_laden() -> dict[str, str]:
    try:
        return json.loads(STATUS_DATEI.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def status_speichern(status: dict[str, str], jetzt: datetime) -> None:
    grenze = jetzt - timedelta(days=7)  # alte Einträge aufräumen
    status = {k: v for k, v in status.items() if datetime.fromisoformat(v) >= grenze}
    STATUS_DATEI.write_text(json.dumps(status, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                            encoding="utf-8")


def loeschen_nach() -> timedelta:
    return timedelta(minutes=int(os.getenv("LOESCHEN_NACH_MINUTEN", "60")))


def loeschliste_laden() -> dict:
    try:
        daten = json.loads(LOESCH_DATEI.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        daten = {}
    daten.setdefault("offen", {})     # Nachrichten-ID -> {"ab": ISO, "webhook": Variablenname}
    daten.setdefault("erledigt", {})  # gelöschte Nachrichten: ID -> ISO-Zeitpunkt
    return daten


def loeschliste_speichern(daten: dict, jetzt: datetime) -> None:
    grenze = jetzt - timedelta(days=14)
    daten["erledigt"] = {k: v for k, v in daten["erledigt"].items()
                         if datetime.fromisoformat(v) >= grenze}
    LOESCH_DATEI.write_text(json.dumps(daten, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                            encoding="utf-8")


def alte_nachrichten_loeschen(jetzt: datetime, dry_run: bool) -> None:
    """Löscht fällige Erinnerungen und die Wochenübersicht nach dem Rennwochenende."""
    if not ja(os.getenv("LOESCHEN"), True):
        return
    liste = loeschliste_laden()
    faellig = [(nid, eintrag["webhook"]) for nid, eintrag in liste["offen"].items()
               if datetime.fromisoformat(eintrag["ab"]) <= jetzt]
    try:
        ueb = json.loads(UEBERSICHT_DATEI.read_text(encoding="utf-8"))
        if (ueb.get("id") and ueb["id"] not in liste["erledigt"]
                and datetime.fromisoformat(ueb["loeschen_ab"]) <= jetzt):
            faellig.append((ueb["id"], "UEBERSICHT"))
    except (FileNotFoundError, ValueError, KeyError):
        pass
    geaendert = False
    for nid, art in faellig:
        name = "Wochenübersicht" if art == "UEBERSICHT" else "Erinnerung"
        if dry_run:
            print(f"🗑️  würde löschen: {name} {nid}")
            continue
        webhook = webhook_url() if art == "UEBERSICHT" else webhook_url(art)
        try:
            nachricht_loeschen(webhook, nid)
        except (RuntimeError, OSError, http.client.HTTPException) as fehler:
            print(f"⚠️  {name} {nid} konnte nicht gelöscht werden: {fehler}", file=sys.stderr)
            continue  # beim nächsten Lauf erneut versuchen
        liste["erledigt"][nid] = jetzt.isoformat()  # auch Erinnerungen, siehe status_vereinen()
        liste["offen"].pop(nid, None)
        geaendert = True
        print(f"🗑️  {name} gelöscht ({nid})", flush=True)
        zeit.sleep(1)
    if geaendert:
        loeschliste_speichern(liste, jetzt)


def status_vereinen(eigen_ordner: Path) -> int:
    """Vereint die in diesem Lauf geschriebenen Dateien (eigen_ordner) mit dem aktuellen Stand
    im Repo. Wird vom Workflow vor dem Push aufgerufen, damit kein Eintrag verloren geht."""
    jetzt = datetime.now(BERLIN)
    eigen_status = eigen_ordner / STATUS_DATEI.name
    if eigen_status.exists():
        status = status_laden()
        status.update(json.loads(eigen_status.read_text(encoding="utf-8")))
        status_speichern(status, jetzt)
    eigen_liste = eigen_ordner / LOESCH_DATEI.name
    if eigen_liste.exists():
        liste = loeschliste_laden()
        andere = json.loads(eigen_liste.read_text(encoding="utf-8"))
        liste["erledigt"].update(andere.get("erledigt", {}))
        liste["offen"].update(andere.get("offen", {}))
        # Was in einem der beiden Stände schon gelöscht wurde, ist nicht mehr offen
        liste["offen"] = {k: v for k, v in liste["offen"].items() if k not in liste["erledigt"]}
        loeschliste_speichern(liste, jetzt)
    return 0


def modus_erinnerungen(args) -> int:
    jetzt = (datetime.strptime(args.jetzt, "%Y-%m-%d %H:%M").replace(tzinfo=BERLIN)
             if args.jetzt else datetime.now(BERLIN))
    vorlauf = timedelta(minutes=int(os.getenv("VORLAUF_MINUTEN", "30")))
    # GitHub startet geplante Läufe oft nur etwa einmal pro Stunde statt alle 15 Minuten.
    # Deshalb: (1) verpasste Sessions bis NACHHOL_MINUTEN nach dem Start nachträglich posten,
    # (2) Sessions, die erst nach dem Vorlauf dran sind, bis WARTEN_MINUTEN vorausschauen und
    #     im laufenden Job bis zum richtigen Zeitpunkt (Start − Vorlauf) warten.
    nachholen = timedelta(minutes=int(os.getenv("NACHHOL_MINUTEN", "60")))
    warten_max = timedelta(minutes=int(os.getenv("WARTEN_MINUTEN", "50")))
    von, bis = jetzt - nachholen, jetzt + vorlauf + warten_max

    alte_nachrichten_loeschen(jetzt, args.dry_run)

    faellig = filtern(alle_events(von, bis, Path(args.datei)), von, bis)
    status = status_laden()
    offen = []
    for e in faellig:
        for s in e.sessions:
            if not s.bestaetigt:
                continue  # Uhrzeit ist nur ein Platzhalter – keine Erinnerung
            schluessel = f"{e.serie}|{e.name}|{s.name}|{s.start.isoformat()}"
            if schluessel not in status:
                offen.append((schluessel, e, s))
    offen.sort(key=lambda x: x[2].start)

    if not offen:
        print("Keine neuen Sessions in den nächsten Minuten.")
        return 0

    webhook = None if args.dry_run else webhook_url("ERINNERUNGEN_WEBHOOK_URL")
    rolle = rollen_id()
    fehler = 0
    for schluessel, e, s in offen:
        ziel = s.start - vorlauf  # gewünschter Zeitpunkt der Erinnerung
        if args.dry_run or args.jetzt:
            aktuell = jetzt
            if ziel > aktuell:
                print(f"⏸️  würde bis {ziel:%H:%M} warten: {e.serie} {e.name} – {s.name}")
                aktuell = ziel
        else:
            warte = (ziel - datetime.now(BERLIN)).total_seconds()
            if warte > 0:
                print(f"⏸️  Warte {warte / 60:.0f} min bis {ziel:%H:%M}: {e.serie} {e.name} – {s.name}",
                      flush=True)
                zeit.sleep(warte)
            aktuell = datetime.now(BERLIN)
        payload = mit_ping(erinnerung(e, s, laeuft_bereits=s.start <= aktuell), rolle)
        if args.dry_run:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            continue
        try:
            antwort = senden(webhook, payload)
        except (RuntimeError, OSError, http.client.HTTPException) as fehlermeldung:
            # Nicht abbrechen: die anderen Sessions trotzdem posten, diese beim nächsten Lauf erneut
            print(f"❌ {e.serie} {e.name} – {s.name}: {fehlermeldung}", file=sys.stderr)
            fehler += 1
            continue
        status[schluessel] = s.start.isoformat()
        status_speichern(status, jetzt)  # sofort merken, falls der Job später abbricht
        if antwort.get("id"):  # zum Löschen nach dem Ende der Session vormerken
            liste = loeschliste_laden()
            liste["offen"][str(antwort["id"])] = {
                "ab": (session_ende(e, s) + loeschen_nach()).isoformat(),
                "webhook": webhook_name("ERINNERUNGEN_WEBHOOK_URL")}
            loeschliste_speichern(liste, jetzt)
        print(f"✅ Erinnerung gepostet: {e.serie} {e.name} – {s.name}", flush=True)
        zeit.sleep(1)  # Discord-Limit freundlich behandeln

    if not args.dry_run:
        status_speichern(status, jetzt)
    return 1 if fehler else 0


def main() -> int:
    p = argparse.ArgumentParser(description="Rennwochenende-Bot für Discord")
    p.add_argument("--erinnerungen", action="store_true",
                   help="Erinnerungen für bald startende Sessions posten")
    p.add_argument("--dry-run", action="store_true", help="Nur anzeigen, nicht senden")
    p.add_argument("--datum", help="Übersicht: Stichtag JJJJ-MM-TT (Standard: heute)")
    p.add_argument("--jetzt", help='Erinnerungen: so tun, als wäre es "JJJJ-MM-TT HH:MM" (Berlin)')
    p.add_argument("--datei", default=str(HIER / "rennen.toml"), help="Pfad zur Renn-Datei")
    p.add_argument("--status-vereinen", metavar="ORDNER",
                   help="Workflow-intern: gepostet.json/loeschen.json aus ORDNER mit dem Repo-Stand vereinen")
    args = p.parse_args()
    if args.status_vereinen:
        return status_vereinen(Path(args.status_vereinen))
    return modus_erinnerungen(args) if args.erinnerungen else modus_uebersicht(args)


if __name__ == "__main__":
    sys.exit(main())
