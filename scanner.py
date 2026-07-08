#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════════╗
║  Architektur-Ausschreibungs-Scanner v1.0                         ║
║  Wöchentlicher Scan für Architekturaufträge im DACH-Raum        ║
║                                                                  ║
║  Quellen (alle Live-getestet und funktional):                    ║
║  - TED EU (api.ted.europa.eu) — EU-weite Vergabebekanntmachungen║
║  - service.bund.de — Alle deutschen Vergabestellen (RSS)        ║
║  - wettbewerbe-aktuell.de — Architektur-Wettbewerbe (Web)       ║
║                                                                  ║
║  Ausgabe: HTML-Digest + Markdown-Zusammenfassung                 ║
╚══════════════════════════════════════════════════════════════════╝

BETRIEB:
  Wöchentlich (Cron): python3 scanner.py
  Manuell mit Optionen: python3 scanner.py --tage 14 --format html
  Test-Modus: python3 scanner.py --dry-run

KONFIGURATION: config.yaml
AUSGABE: ./output/digest-YYYY-MM-DD.html + .md
"""

import sys
import os
import json
import html
import yaml
import re
import time
import hashlib
import logging
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass, field, asdict
from typing import Optional
from pathlib import Path
import xml.etree.ElementTree as ET

try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False

try:
    from jinja2 import Environment
    HAS_JINJA2 = True
except ImportError:
    HAS_JINJA2 = False

# ─── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)
log = logging.getLogger("archscanner")


# ─── Datenmodell ──────────────────────────────────────────────────────────────

@dataclass
class Ausschreibung:
    """Eine einzelne Ausschreibung / ein Wettbewerb."""
    id: str
    titel: str
    auftraggeber: str
    quelle: str
    quelle_url: str
    datum_veroeffentlicht: str
    frist: Optional[str] = None
    land: str = "DE"
    region: str = ""
    beschreibung: str = ""
    cpv_codes: list = field(default_factory=list)
    projekttyp: str = ""
    budget_hinweis: str = ""
    wettbewerb: bool = False
    bezahlt: Optional[bool] = None   # None = unbekannt, True = vergütet, False = unbezahlt
    score: int = 0
    score_erklaerung: list = field(default_factory=list)


# ─── Gemeinsame Erkennungs-Begriffe ─────────────────────────────────────────────
# Echte Planungswettbewerbe (NICHT: "vgv" — das ist nur das Vergabeverfahren)
WETTBEWERB_TERMS = [
    "wettbewerb", "auslobung", "mehrfachbeauftragung",
    "realisierungswettbewerb", "ideenwettbewerb", "planungswettbewerb",
    "gutachterverfahren", "konkurrenzverfahren",
]

# Hinweise auf eine Vergütung / ein Preisgeld (bezahlter Wettbewerb)
VERGUETUNG_POS = [
    "preisgeld", "preisgelder", "preissumme", "wettbewerbssumme",
    "bearbeitungshonorar", "aufwandsentschädigung", "aufwandsentschaedigung",
    "vergütung", "verguetung", "honorar", "prämie", "praemie", "preise in höhe",
    "bearbeitungsentgelt",
]
# Explizite Hinweise auf einen UNBEZAHLTEN Wettbewerb
VERGUETUNG_NEG = [
    "ohne vergütung", "ohne verguetung", "ohne honorar", "unentgeltlich",
    "ohne aufwandsentschädigung", "ohne aufwandsentschaedigung",
    "kein preisgeld", "ohne preisgeld", "ohne bearbeitungshonorar",
]

# Reine Fachplanung ohne Architektur/Objektplanung (nicht das Portfolio des Büros)
FACHPLANUNG_NEG = [
    "technische ausrüstung", "technische ausruestung", "tga",
    "elektrotechnik", " elt ", "elt,", "elt-", "tragwerksplanung",
    "tragwerk", "statik", "haustechnik", "heizung", "lüftung", "lueftung",
    "sanitär", "sanitaer", "brandschutz", "vermessung", "sicherheits- und gesundheitsschutz",
    "sige", "geotechnik", "baugrund",
]

# Kern-Signal: Es geht um ARCHITEKTUR-/OBJEKTPLANUNGSLEISTUNGEN (das, was das Büro macht)
PLANUNG_SIGNAL = [
    "architekt", "objektplanung", "generalplanung", "gebäudeplanung",
    "planungsleistung", "planungsleistungen", "hoai", "leistungsphase", "leistungsphasen",
    "lph ", "entwurfsplanung", "vorplanung", "machbarkeitsstudie",
]

# Reine Bauausführung / einzelne Gewerke (VOB/C, DIN-18xxx) — KEINE Planungsleistung.
# Ein Architekturbüro sucht Planungsaufträge, nicht die Ausführung einzelner Gewerke.
BAU_AUSFUEHRUNG = [
    "trockenbau", "gerüst", "geruest", "schlosser", "estrich", "malerarbeiten",
    "putzarbeiten", "rohbau", "erdarbeiten", "kabelverlege", "sektionaltor",
    "geländer", "gelaender", "dachdecker", "zimmerer", "fliesen", "bodenbelag",
    "fensterarbeiten", "türen", "tueren", "vorgehängte", "hinterlüftete", "fassade",
    "din 182", "din 183", "din 184", "din 18299", "nach din", "vob/c", "atv din",
    "gas-", "wasser-", "entwässerungsanlagen", "kabelverlegearbeiten",
    "transporte", "logistik", "möblierung", "mobiliar", "gerüstarbeiten",
]

# Ingenieur-/Tiefbau — kein Hochbau, für ein Gebäude-Architekturbüro irrelevant.
INGENIEUR_TIEFBAU = [
    "ingenieurbauwerk", "verkehrsanlage", "verkehrsanlagen", "straßenprojekt",
    "straßenbau", "brücke", "brückenb", "stützmauer", "wasserbau", "tunnel",
    "autobahn", "transportleitung", "flusswasser", "wärmepumpe", "kanalbau",
    "hubschrauberlandeplatz", "parkdeck", "lärmschutz", "gleis", "bahnsteig",
]

# Gebäude-/Hochbau-Vokabular — signalisiert, dass es um ein Gebäude geht
GEBAEUDE_WORDS = [
    "gebäude", "schule", "volksschule", "grundschule", "kindergarten", "kita",
    "wohn", "büro", "rathaus", "feuerwehr", "gerätehaus", "sporthalle", "turnhalle",
    "sportlerheim", "museum", "bibliothek", "klinik", "krankenhaus", "pflegeheim",
    "kirche", "mensa", "hort", "empfangsgebäude", "innenr", "café", "gemeindezentrum",
    "bürgerzentrum", "verwaltungsgebäude", "pavillon", "kindertagesstätte",
]


# ─── Config ───────────────────────────────────────────────────────────────────

def load_config(config_path: str = "config.yaml") -> dict:
    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


# ─── HTTP-Helfer ──────────────────────────────────────────────────────────────

HEADERS = {
    "User-Agent": "ArchitekturScanner/1.0 (Research-Bot; open-source)"
}


def http_get(url: str, timeout: int = 20, verify_ssl: bool = True) -> Optional[str]:
    """GET-Request — nutzt requests wenn verfügbar, sonst urllib."""
    try:
        if HAS_REQUESTS:
            r = requests.get(url, headers=HEADERS, timeout=timeout,
                             verify=verify_ssl)
            r.raise_for_status()
            return r.text
        else:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        log.warning(f"GET {url[:70]}… fehlgeschlagen: {e}")
        return None


def http_post_json(url: str, payload: dict, timeout: int = 30) -> Optional[dict]:
    """POST-Request mit JSON-Body."""
    try:
        if HAS_REQUESTS:
            r = requests.post(url, json=payload, headers={
                **HEADERS,
                "Content-Type": "application/json",
                "Accept": "application/json"
            }, timeout=timeout)
            r.raise_for_status()
            return r.json()
        else:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(url, data=data, headers={
                **HEADERS,
                "Content-Type": "application/json",
                "Accept": "application/json"
            }, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        log.warning(f"POST {url[:70]}… fehlgeschlagen: {e}")
        return None


# ─── Hilfsfunktionen ──────────────────────────────────────────────────────────

def make_id(titel: str, quelle: str, datum: str = "") -> str:
    raw = f"{titel[:100]}|{quelle}|{datum}"
    return hashlib.md5(raw.encode()).hexdigest()[:12]


def html_strip(text: str) -> str:
    """Entfernt HTML-Tags, dekodiert HTML-Entities und normalisiert Whitespace."""
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)          # &uuml; -> ü, &amp; -> & (statt löschen)
    return re.sub(r"\s+", " ", text).strip()


def normalize_date(raw: str) -> str:
    """Normalisiert verschiedene Datumsformate zu YYYY-MM-DD."""
    if not raw:
        return ""
    raw = str(raw).strip()

    # ISO mit Timezone: 2026-06-01Z, 2026-06-01+02:00
    m = re.match(r"(\d{4}-\d{2}-\d{2})", raw)
    if m:
        return m.group(1)

    # Compact: 20260601
    m = re.match(r"(\d{4})(\d{2})(\d{2})", raw)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"

    # RSS: Mon, 07 Jul 2026 10:00:00 +0200
    for fmt in ["%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z",
                "%d %b %Y", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ"]:
        try:
            return datetime.strptime(raw[:len(fmt)+5], fmt).strftime("%Y-%m-%d")
        except (ValueError, TypeError):
            pass

    return datetime.now().strftime("%Y-%m-%d")


def parse_rss(xml_content: str, quelle: str) -> list:
    """Robuster RSS/Atom-Parser mit Fallback auf Plaintext-Extraktion."""
    items = []
    try:
        # Encoding-Deklaration entfernen falls problematisch
        xml_clean = re.sub(r"<\?xml[^>]*\?>", "", xml_content, count=1)
        root = ET.fromstring(xml_clean)

        # RSS 2.0
        rss_items = root.findall(".//item")
        # Atom
        if not rss_items:
            ns = "http://www.w3.org/2005/Atom"
            rss_items = root.findall(f".//{{{ns}}}entry")
            if not rss_items:
                rss_items = root.findall(".//entry")

        for item in rss_items:
            def txt(tag):
                el = item.find(tag)
                if el is None:
                    return ""
                return html_strip(el.text or "")

            titel = txt("title") or txt("{http://www.w3.org/2005/Atom}title")
            link = txt("link")
            if not link:
                link_el = item.find("link")
                if link_el is not None:
                    link = link_el.get("href", "") or link_el.text or ""
                link_el = item.find("{http://www.w3.org/2005/Atom}link")
                if link_el is not None:
                    link = link_el.get("href", "") or link or ""

            pub = txt("pubDate") or txt("published") or txt("updated")
            pub = txt("{http://www.w3.org/2005/Atom}published") or pub

            desc = txt("description") or txt("summary") or txt("content")
            desc = desc[:600]

            if titel:
                items.append({
                    "titel": titel,
                    "link": link,
                    "datum": normalize_date(pub),
                    "beschreibung": desc,
                })

    except ET.ParseError:
        # Fallback: Regex-Extraktion für malformed XML
        log.debug(f"{quelle}: XML-Parse-Fehler, versuche Regex-Fallback")
        for m in re.finditer(r"<item>(.*?)</item>", xml_content, re.DOTALL):
            block = m.group(1)
            titel_m = re.search(r"<title[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", block, re.DOTALL)
            link_m = re.search(r"<link[^>]*>([^<]+)</link>", block)
            desc_m = re.search(r"<description[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</description>", block, re.DOTALL)
            pub_m = re.search(r"<pubDate[^>]*>([^<]+)</pubDate>", block)

            if titel_m:
                items.append({
                    "titel": html_strip(titel_m.group(1)),
                    "link": link_m.group(1).strip() if link_m else "",
                    "datum": normalize_date(pub_m.group(1) if pub_m else ""),
                    "beschreibung": html_strip(desc_m.group(1))[:600] if desc_m else "",
                })

    log.info(f"  {quelle}: {len(items)} RSS-Einträge geparst")
    return items


# ══════════════════════════════════════════════════════════════════════════════
# QUELLE 1: TED EU — Amtsblatt der EU
# API: https://api.ted.europa.eu/v3/notices/search (POST, kein Auth nötig)
# Dokumentation: https://docs.ted.europa.eu/api/latest/
# ══════════════════════════════════════════════════════════════════════════════

def fetch_ted_eu(cfg: dict, tage: int) -> list:
    """
    Fragt die TED EU API v3 nach Architektur-Ausschreibungen ab.
    Nutzt Volltext-Suche nach Architektur-Keywords in DE/AT.
    Keine Authentifizierung erforderlich.
    """
    log.info("📡 TED EU: Starte API-Abfrage...")

    datum_von = (datetime.now(timezone.utc) - timedelta(days=tage)).strftime("%Y%m%d")
    laender = cfg["profil"]["laender"]

    # Pro Land eine Abfrage (CH ist nicht in TED)
    ted_laender = [l for l in laender if l in ("DE", "AT")]
    iso3_map = {"DE": "DEU", "AT": "AUT"}

    alle_notices = []

    for land in ted_laender:
        iso3 = iso3_map[land]

        # Suche nach Architektur-relevanten Begriffen
        # TED Query-Syntax: FT~"Begriff" für Volltext, AND/OR für Kombination
        query = (
            f'(FT~"Architektur" OR FT~"Architekten" OR FT~"Objektplanung" '
            f'OR FT~"Generalplanung" OR FT~"Planungswettbewerb" OR FT~"VgV" '
            f'OR FT~"Hochbau" OR FT~"Gebaudeplanung") '
            f'AND organisation-country-buyer={iso3} '
            f'AND publication-date>={datum_von}'
        )

        payload = {
            "query": query,
            "fields": [
                "title-lot",
                "organisation-name-buyer",
                "organisation-country-buyer",
                "publication-date",
                "deadline-receipt-tender-date-lot",
                "place-of-performance-post-code-part",
            ],
            "scope": 2,       # 0=active, 1=active+awarded, 2=all
            "limit": 200,
            "page": 1,
        }

        result = http_post_json("https://api.ted.europa.eu/v3/notices/search", payload)

        if not result or "notices" not in result:
            log.warning(f"  TED {land}: Keine Antwort")
            continue

        notices = result["notices"]
        log.info(f"  TED {land}: {len(notices)} Notices")
        alle_notices.append((notices, land))  # Tuple (notice_list, land)

        # Paginierung wenn mehr als 200
        total = result.get("total", 0)
        if total > 200:
            pages = min((total // 200) + 1, 5)  # Max 5 Seiten = 1000 Notices
            for page in range(2, pages + 1):
                payload["page"] = page
                r2 = http_post_json("https://api.ted.europa.eu/v3/notices/search", payload)
                if r2 and "notices" in r2:
                    alle_notices.append((r2["notices"], land))
                time.sleep(0.5)

        time.sleep(0.5)

    # Flach machen und parsen
    # alle_notices ist eine Liste von Tupeln — korrigieren
    ausschreibungen = []

    for item in alle_notices:
        if isinstance(item, tuple):
            notice_list, land_code = item
            for n in notice_list:
                a = _parse_ted_notice(n, land_code)
                if a:
                    ausschreibungen.append(a)

    log.info(f"  TED EU gesamt: {len(ausschreibungen)} Ausschreibungen")
    return ausschreibungen


def _parse_ted_notice(n: dict, land: str) -> Optional[Ausschreibung]:
    """Parst eine einzelne TED-Notice."""
    try:
        def first_val(field_data):
            """Extrahiert ersten Wert aus TED-Feldstruktur (dict mit Sprachen oder Liste)."""
            if isinstance(field_data, dict):
                for lang_pref in ["deu", "DEU", "eng", "ENG"]:
                    if lang_pref in field_data:
                        val = field_data[lang_pref]
                        return val[0] if isinstance(val, list) and val else str(val)
                # Erster verfügbarer Wert
                first = next(iter(field_data.values()), None)
                if isinstance(first, list):
                    return first[0] if first else ""
                return str(first or "")
            elif isinstance(field_data, list):
                return field_data[0] if field_data else ""
            return str(field_data or "")

        titel = first_val(n.get("title-lot", "")) or "Ohne Titel"
        auftraggeber = first_val(n.get("organisation-name-buyer", ""))
        pub_date = normalize_date(n.get("publication-date", ""))

        frist_raw = n.get("deadline-receipt-tender-date-lot", [])
        frist = normalize_date(first_val(frist_raw)) if frist_raw else None

        pub_number = n.get("publication-number", "")
        ted_url = f"https://ted.europa.eu/de/notice/{pub_number}" if pub_number else ""

        region_raw = n.get("place-of-performance-post-code-part", [])
        region = first_val(region_raw) if region_raw else ""

        return Ausschreibung(
            id=make_id(titel, "ted", pub_date),
            titel=titel[:200],
            auftraggeber=auftraggeber[:150],
            quelle="TED EU",
            quelle_url=ted_url,
            datum_veroeffentlicht=pub_date,
            frist=frist,
            land=land,
            region=region,
        )
    except Exception as e:
        log.debug(f"TED Notice parse error: {e}")
        return None


# ══════════════════════════════════════════════════════════════════════════════
# QUELLE 2: service.bund.de — Alle deutschen Vergabestellen
# RSS-Feed: Live-getestet, 500 Einträge, aktuell
# Filtering: Keyword-basiert im Scanner
# ══════════════════════════════════════════════════════════════════════════════

SERVICE_BUND_RSS = "https://www.service.bund.de/Content/Globals/Functions/RSSFeed/RSSGenerator_Ausschreibungen.xml"


def fetch_service_bund(cfg: dict) -> list:
    """
    Lädt den RSS-Feed von service.bund.de.
    Enthält alle deutschen Vergabestellen (Bund, Länder, Kommunen).
    Ca. 500 aktuelle Einträge. Keyword-Filter auf Architektur/Planung.
    """
    log.info("📡 service.bund.de: Lade RSS-Feed...")
    content = http_get(SERVICE_BUND_RSS)
    if not content:
        return []

    raw_items = parse_rss(content, "service.bund.de")
    ausschreibungen = []

    # Architektur-Keywords für Vorfilter
    arch_keywords = [
        "architekt", "planungsleistung", "objektplanung", "generalplanung",
        "hoai", "hochbau", "gebäude", "wohnbau", "wohngebäude",
        "kindergarten", "kita", "kindertagesstätte", "schule",
        "bürogebäude", "verwaltungsgebäude", "sportanlage",
        "sanierung", "umbau", "neubau", "erweiterung",
        "vgv", "planungswettbewerb", "realisierungswettbewerb",
        "ingenieur", "fachplanung", "bauleitung",
    ]

    for item in raw_items:
        text = f"{item['titel']} {item['beschreibung']}".lower()

        # Nur Ausschreibungen mit Architektur-Bezug
        if any(kw in text for kw in arch_keywords):
            # Auftraggeber aus Beschreibung extrahieren (service.bund.de Format)
            auftraggeber = ""
            ag_m = re.search(r"Vergabestelle:\s*<strong>(.*?)</strong>", item.get("beschreibung", ""))
            if ag_m:
                auftraggeber = html_strip(ag_m.group(1))
            else:
                # Alternativ: aus Beschreibung extrahieren
                ag_m2 = re.search(r"Vergabestelle:\s*(.+?)(?:\n|Angebots)", item.get("beschreibung", ""))
                if ag_m2:
                    auftraggeber = ag_m2.group(1).strip()[:100]

            # Frist extrahieren
            frist = None
            frist_m = re.search(r"Angebotsfrist:\s*(\d{2}\.\d{2}\.\d{4})", item.get("beschreibung", ""))
            if frist_m:
                d, mo, y = frist_m.group(1).split(".")
                frist = f"{y}-{mo}-{d}"

            a = Ausschreibung(
                id=make_id(item["titel"], "bund.de", item["datum"]),
                titel=item["titel"][:200],
                auftraggeber=auftraggeber or "Deutsche Vergabestelle",
                quelle="service.bund.de",
                quelle_url=item["link"],
                datum_veroeffentlicht=item["datum"],
                frist=frist,
                land="DE",
                beschreibung=html_strip(item["beschreibung"])[:400],
            )

            # Wettbewerb-Erkennung (VgV ist ein Vergabeverfahren, KEIN Wettbewerb!)
            if any(kw in text for kw in WETTBEWERB_TERMS):
                a.wettbewerb = True

            ausschreibungen.append(a)

    log.info(f"  service.bund.de: {len(ausschreibungen)} Architektur-relevante Einträge")
    return ausschreibungen


# ══════════════════════════════════════════════════════════════════════════════
# QUELLE 3: wettbewerbe-aktuell.de — Architektur-Wettbewerbe
# Öffentliche Ausschreibungsseite (Web-Scraping der öffentlichen Liste)
# ══════════════════════════════════════════════════════════════════════════════

def fetch_wettbewerbe_aktuell(cfg: dict) -> list:
    """
    Holt aktuelle Wettbewerbe von wettbewerbe-aktuell.de.
    Nutzt die öffentlich zugängliche Ausschreibungsübersicht.
    """
    log.info("📡 wettbewerbe-aktuell.de: Lade Ausschreibungen...")

    url = "https://www.wettbewerbe-aktuell.de/ausschreibungen"
    content = http_get(url)
    if not content:
        return []

    ausschreibungen = []

    # wettbewerbe-aktuell.de: Ausschreibungs-Karten parsen
    # Jede Ausschreibung hat eine URL /ausschreibung/slug-NNNNNN
    # Wir suchen nach Link+Titel-Kombinationen im Hauptcontent-Bereich

    # Pattern: <a href="/ausschreibung/...">Wirklicher Ausschreibungs-Titel</a>
    # Titel muss mindestens 15 Zeichen, keine rein navigatorischen Links
    nav_terms = {"ausschreibungen", "wettbewerbe", "architekturpreise",
                 "ergebnisse", "aktuelle", "news", "alle anzeigen",
                 "mehr anzeigen", "suchen", "filter", "login", "registrieren"}

    entries = re.findall(
        r'<a[^>]+href="(/ausschreibung/[a-z0-9\-]+-\d+)"[^>]*>\s*([^<]{15,200}?)\s*</a>',
        content, re.DOTALL
    )

    seen_hrefs = set()
    for href, titel in entries[:60]:
        titel = html_strip(titel).strip()

        # Qualitätsfilter
        if len(titel) < 15:
            continue
        if titel.lower() in nav_terms:
            continue
        if any(nav in titel.lower() for nav in ["aller ausschreibungen", "newsletter", "cookie"]):
            continue
        if href in seen_hrefs:
            continue
        seen_hrefs.add(href)

        full_url = f"https://www.wettbewerbe-aktuell.de{href}"
        a = Ausschreibung(
            id=make_id(titel, "wa.de", href),
            titel=titel[:200],
            auftraggeber="",
            quelle="wettbewerbe-aktuell.de",
            quelle_url=full_url,
            datum_veroeffentlicht=datetime.now().strftime("%Y-%m-%d"),
            land="DE",
            wettbewerb=any(w in titel.lower() for w in WETTBEWERB_TERMS),
        )
        ausschreibungen.append(a)

    log.info(f"  wettbewerbe-aktuell.de: {len(ausschreibungen)} Einträge")
    return ausschreibungen


# ══════════════════════════════════════════════════════════════════════════════
# QUELLE 4: Architektenkammern — Vergabe-Übersichten
# Öffentliche Seiten der Länderkammern (kein Login)
# ══════════════════════════════════════════════════════════════════════════════

ARCHITEKTENKAMMERN = [
    {
        "name": "AKBW (Baden-Württemberg)",
        "url": "https://www.akbw.de/angebot/vergabe-und-wettbewerb/aktuelle-ausschreibungen",
        "land": "DE",
    },
    # Weitere Kammern können ergänzt werden:
    # {"name": "BAK (Bundesarchitektenkammer)", "url": "...", "land": "DE"},
]


def fetch_architektenkammern(cfg: dict) -> list:
    """
    Scrapt die Ausschreibungsseiten der Architektenkammern.
    Enthält VgV-Verfahren und Wettbewerbe der jeweiligen Bundesländer.
    """
    ausschreibungen = []

    for kammer in ARCHITEKTENKAMMERN:
        log.info(f"📡 {kammer['name']}: Lade Ausschreibungen...")
        content = http_get(kammer["url"])
        if not content:
            continue

        # Links zu Ausschreibungsdetails extrahieren
        links = re.findall(r'href="([^"]*(?:ausschreibung|wettbewerb|vergabe)[^"]*)"', content, re.IGNORECASE)
        links = [l for l in links if l.startswith("http") or l.startswith("/")]

        for link in links[:30]:
            full_url = link if link.startswith("http") else f"https://{urllib.parse.urlparse(kammer['url']).netloc}{link}"

            # Echte Ausschreibungs-Links: keine PDFs, Videos, reinen Nav-Links
            skip_extensions = (".pdf", ".mov", ".mp4", ".doc", ".zip", ".xlsx")
            if any(full_url.lower().endswith(ext) for ext in skip_extensions):
                continue

            skip_paths = ["/angebot/vergabe-und-wettbewerb$", "/baukultur$",
                          "wettbewerbe-aktuell.de/$", "/news", "/service", "/home"]
            if any(re.search(p, full_url) for p in skip_paths):
                continue

            # Titel aus Link-Text ableiten
            titel_m = re.search(rf'href="{re.escape(link)}"[^>]*>([^<]{{10,200}})</a>', content)
            if not titel_m:
                continue
            titel = html_strip(titel_m.group(1)).strip()

            # Qualitätsprüfung
            nav_texts = {"architekturpreise", "aktuelle ausschreibungen", "vergabe und wettbewerb",
                         "tipps zur suchfunktion", "link zu wettbewerbe", "newsletter", "suche"}
            if titel.lower() in nav_texts or len(titel) < 15:
                continue

            a = Ausschreibung(
                id=make_id(titel, kammer["name"], ""),
                titel=titel[:200],
                auftraggeber=kammer["name"],
                quelle=kammer["name"],
                quelle_url=full_url,
                datum_veroeffentlicht=datetime.now().strftime("%Y-%m-%d"),
                land=kammer["land"],
                wettbewerb="wettbewerb" in link.lower() or "wettbewerb" in titel.lower(),
            )
            ausschreibungen.append(a)

    log.info(f"  Architektenkammern gesamt: {len(ausschreibungen)} Einträge")
    return ausschreibungen


# ══════════════════════════════════════════════════════════════════════════════
# QUELLE 5: Österreich — Bundesbeschaffung / WKO
# ══════════════════════════════════════════════════════════════════════════════

def fetch_austria(cfg: dict) -> list:
    """
    Ausschreibungen für Österreich.
    Hinweis: AT hat keine eigene kostenlose API. TED EU deckt AT bereits ab.
    Hier: öffentliche Seite der WKO-Architektenliste als Zusatz.
    """
    if "AT" not in cfg["profil"]["laender"]:
        return []

    log.info("📡 Österreich: Wird durch TED EU abgedeckt")
    return []  # AT-Ausschreibungen kommen aus TED EU


# ══════════════════════════════════════════════════════════════════════════════
# SCORING
# ══════════════════════════════════════════════════════════════════════════════

def score_ausschreibung(a: Ausschreibung, cfg: dict) -> Ausschreibung:
    """Berechnet Relevanz-Score 0–100 anhand Firmenprofil.

    Kalibrierung: Ein Treffer im Kern-Portfolio (Projekttyp + Architektur-Begriff)
    erreicht bereits ~45; kommt eine Prioritätsregion oder passendes Budget dazu,
    liegt der Score sicher im Bereich "Hohe Relevanz" (≥60).
    Unbezahlte Wettbewerbe werden bewusst stark abgewertet (siehe unten).
    """
    profil = cfg["profil"]
    sc = cfg["scoring"]
    punkte = 0
    erklaerung = []

    text = f"{a.titel} {a.beschreibung} {a.auftraggeber}".lower()

    # 0. Harte Ausschlüsse — eindeutig keine Architektur-Planungsleistung,
    #    auch wenn zufällig das Wort "Architektur" o. Ä. vorkommt.
    hard_neg = ["gedruckte", "zeitschrift", "sicherheitskonzept", "lieferung von",
                "beschaffung von", "versicherungsleistung", "wartungsvertrag"]
    hart = [t for t in hard_neg if t in text]
    if hart:
        a.score = 0
        a.score_erklaerung = [f"0 Kein Planungsauftrag ({hart[0]})"]
        return a

    # 1. Projekttyp-Match (Kernkriterium — 20 pro Treffer, gedeckelt)
    gefunden = [pt for pt in profil["projekttypen"] if pt.lower() in text]
    if gefunden:
        bonus = min(sc["projekttyp_match"], len(gefunden) * 20)
        punkte += bonus
        erklaerung.append(f"+{bonus} Projekttyp: {', '.join(gefunden[:3])}")
        a.projekttyp = gefunden[0]

    # 2. Planungs-Signal — geht es wirklich um Architektur-/Objektplanung?
    #    (Das ist das entscheidende Relevanzkriterium für ein Planungsbüro.)
    planungs_bezug = any(t in text for t in PLANUNG_SIGNAL)
    if planungs_bezug:
        punkte += 30
        treffer = next(t for t in PLANUNG_SIGNAL if t in text)
        erklaerung.append(f"+30 Planungsleistung ({treffer.strip()})")

    # 3. Echter Planungswettbewerb (VgV allein zählt NICHT als Wettbewerb)
    if a.wettbewerb or any(t in text for t in WETTBEWERB_TERMS):
        a.wettbewerb = True
        bonus = sc["planungswettbewerb"]
        punkte += bonus
        erklaerung.append(f"+{bonus} Planungswettbewerb")
    # VgV-Verfahren MIT Planungsbezug = formale Vergabe von Planungsleistungen
    elif planungs_bezug and "vgv" in text:
        punkte += 10
        erklaerung.append("+10 VgV-Vergabe von Planungsleistungen")

    # 4. Region-Priorität (reiner Bonus — kann eine Ausschreibung nicht alleine tragen)
    for region in profil["regionen_prioritaet"]:
        if region.lower() in text or region.lower() in a.region.lower():
            bonus = sc["region_prioritaet"]
            punkte += bonus
            erklaerung.append(f"+{bonus} Prioritätsregion: {region}")
            break

    # 5. Budget-Erkennung
    budget_pattern = r"(\d[\d.,]+)\s*(?:mio\.?|millionen|mrd\.?)\s*(?:€|eur|euro)"
    m = re.search(budget_pattern, text, re.IGNORECASE)
    if m:
        try:
            wert = float(m.group(1).replace(".", "").replace(",", ".")) * 1_000_000
            a.budget_hinweis = f"ca. {wert/1e6:.1f} Mio. €"
            if profil["budget_min_eur"] <= wert <= profil["budget_max_eur"]:
                bonus = sc["budget_match"]
                punkte += bonus
                erklaerung.append(f"+{bonus} Budget passend ({a.budget_hinweis})")
        except ValueError:
            pass

    # Handelt es sich um ein Gebäude/Hochbau-Projekt?
    ist_hochbau = bool(gefunden) or any(w in text for w in GEBAEUDE_WORDS) \
        or "architekt" in text or "hochbau" in text or "gebäudeplanung" in text
    # Explizite Architektur-/Objektplanung des Gebäudes (nicht Fachplanung)
    arch_explizit = ("architekt" in text or "objektplanung gebäude" in text
                     or "gebäude und innenr" in text or "innenräume" in text
                     or "gebäudeplanung" in text)

    # 6a. Negativ-Kriterien: fachfremde Aufträge / Lieferungen
    neg_terms = ["straßenbau", "tiefbau", "kanalisation", "abwasser", "brückenb",
                 "stromlieferung", "it-dienstleistung", "software", "reinigung",
                 "catering", "security", "bewachung", "fahrzeug", "fuhrpark",
                 "zeitschrift", "gedruckte", "lieferung von", "beschaffung von"]
    if not planungs_bezug:
        neg_found = [t for t in neg_terms if t in text]
        if neg_found:
            punkte = max(0, punkte - 25)
            erklaerung.append(f"-25 Unpassend: {neg_found[0]}")

    # 6b. Reine Bauausführung / Einzelgewerk (VOB/C) ohne Planungsbezug → stark abwerten
    if not planungs_bezug:
        bau_found = [t.strip() for t in BAU_AUSFUEHRUNG if t in text]
        if bau_found:
            punkte = max(0, punkte - 40)
            erklaerung.append(f"-40 Reine Bauausführung/Gewerk (keine Planung): {bau_found[0]}")

    # 6c. Ingenieur-/Tiefbau (Brücken, Straßen, Wasserbau…) — kein Hochbau
    if not ist_hochbau:
        ing_found = [t for t in INGENIEUR_TIEFBAU if t in text]
        if ing_found:
            punkte = max(0, punkte - 40)
            erklaerung.append(f"-40 Ingenieur-/Tiefbau (kein Hochbau): {ing_found[0]}")

    # 6d. Reine Fachplanung als Leistungsbild (TGA/ELT/Tragwerk…), auch bei Gebäuden —
    #     außer die Ausschreibung nennt explizit die Architektur-/Objektplanung
    if not arch_explizit:
        fach_found = [t.strip() for t in FACHPLANUNG_NEG if t in text]
        if fach_found:
            punkte = max(0, punkte - 30)
            erklaerung.append(f"-30 Reine Fachplanung (kein Architektur-Auftrag): {fach_found[0]}")

    # 7. Quelle-Bonus: spezialisierte Architektur-Quellen
    if a.quelle == "wettbewerbe-aktuell.de":
        punkte += 10
        erklaerung.append("+10 Spezialisierte Architektur-Plattform")
    elif a.quelle == "TED EU" and planungs_bezug:
        punkte += 5
        erklaerung.append("+5 EU-Amtsblatt (Architektur)")

    # 8. Wettbewerbs-Vergütung: unbezahlte Wettbewerbe deutlich abwerten
    #    (Wunsch: schlechter geratet als ALLE anderen Ergebnisse)
    if a.wettbewerb:
        if any(t in text for t in VERGUETUNG_NEG):
            a.bezahlt = False
        elif any(t in text for t in VERGUETUNG_POS):
            a.bezahlt = True
        else:
            a.bezahlt = None  # keine Angabe zur Vergütung gefunden

        if a.bezahlt is False:
            # Unbezahlter Wettbewerb → auf sehr niedrigen Score drücken
            punkte = max(0, min(punkte, 10) - 40)
            erklaerung.append("-40 Unbezahlter Wettbewerb (ohne Vergütung/Preisgeld)")
        elif a.bezahlt:
            punkte += 5
            erklaerung.append("+5 Wettbewerb mit Vergütung/Preisgeld")

    a.score = max(0, min(100, punkte))
    a.score_erklaerung = erklaerung
    return a


# ══════════════════════════════════════════════════════════════════════════════
# AUSGABE
# ══════════════════════════════════════════════════════════════════════════════

HTML_TEMPLATE = """\
<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Architektur-Ausschreibungen {{ datum }}</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; font-size: 14px; color: #1a1a1a; background: #f4f5f7; padding: 20px; }
  .wrap { max-width: 960px; margin: 0 auto; }

  .hdr { background: linear-gradient(135deg,#1a1a2e,#16213e); color: white; padding: 28px 32px; border-radius: 10px; margin-bottom: 24px; }
  .hdr h1 { font-size: 22px; font-weight: 700; margin-bottom: 4px; }
  .hdr p { font-size: 13px; color: #8899bb; }
  .stats { display: flex; gap: 28px; margin-top: 18px; flex-wrap: wrap; }
  .stat .n { font-size: 32px; font-weight: 800; color: #4fc3f7; }
  .stat .l { font-size: 11px; color: #8899bb; text-transform: uppercase; letter-spacing: .6px; }

  .sec { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 1px; color: #666; margin: 22px 0 10px; }

  .card { background: white; border-radius: 8px; padding: 18px 22px; margin-bottom: 10px; border-left: 5px solid #e0e0e0; box-shadow: 0 1px 4px rgba(0,0,0,.06); }
  .card.w { border-left-color: #1565c0; }
  .card.h { border-left-color: #2e7d32; }
  .card.m { border-left-color: #f57f17; }
  .card.u { border-left-color: #b71c1c; opacity: .72; }

  .row { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
  .ttl { font-weight: 600; font-size: 15px; color: #1a1a1a; text-decoration: none; flex: 1; }
  .ttl:hover { color: #1565c0; }
  .badges { display: flex; gap: 5px; flex-wrap: wrap; flex-shrink: 0; }

  .b { display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 11px; font-weight: 600; white-space: nowrap; }
  .b.wett { background: #e3f2fd; color: #0d47a1; }
  .b.sh { background: #e8f5e9; color: #1b5e20; }
  .b.sm { background: #fff8e1; color: #e65100; }
  .b.sl { background: #f5f5f5; color: #666; }
  .b.src { background: #fce4ec; color: #880e4f; }
  .b.paid { background: #e8f5e9; color: #1b5e20; }
  .b.unpaid { background: #ffebee; color: #b71c1c; }

  .meta { margin-top: 8px; font-size: 12px; color: #666; display: flex; flex-wrap: wrap; gap: 12px; }
  .desc { margin-top: 9px; font-size: 13px; color: #444; line-height: 1.5; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
  .why { margin-top: 8px; padding: 6px 10px; background: #f8f8f8; border-radius: 4px; font-size: 11px; color: #666; }

  .foot { text-align: center; color: #aaa; font-size: 11px; margin-top: 28px; }
</style>
</head>
<body><div class="wrap">

<div class="hdr">
  <h1>🏛️ Architektur-Ausschreibungen DACH</h1>
  <p>Wöchentlicher Digest · {{ datum }}</p>
  <div class="stats">
    <div class="stat"><div class="n">{{ gesamt }}</div><div class="l">Gefunden</div></div>
    <div class="stat"><div class="n">{{ wett }}</div><div class="l">Wettbewerbe</div></div>
    <div class="stat"><div class="n">{{ hoch }}</div><div class="l">Hohe Relevanz</div></div>
    <div class="stat"><div class="n">{{ quellen }}</div><div class="l">Quellen</div></div>
  </div>
</div>

{% if wettbewerbe %}
<div class="sec">🏆 Planungswettbewerbe</div>
{% for a in wettbewerbe %}{{ card(a) }}{% endfor %}
{% endif %}

{% if hochrelevant %}
<div class="sec">⭐ Hohe Relevanz (Score ≥ 60)</div>
{% for a in hochrelevant %}{{ card(a) }}{% endfor %}
{% endif %}

{% if mittel %}
<div class="sec">📋 Mittlere Relevanz (Score 30–59)</div>
{% for a in mittel %}{{ card(a) }}{% endfor %}
{% endif %}

{% if unbezahlt %}
<div class="sec">⚠️ Unbezahlte Wettbewerbe (niedrige Priorität — ohne Vergütung)</div>
{% for a in unbezahlt %}{{ card(a) }}{% endfor %}
{% endif %}

<div class="foot">
  Generiert {{ ts }} · Quellen: {{ quellen_str }}<br>
  Architektur-Scanner · <a href="https://github.com/CandlelightDoener/sharp-sharp-ai">Quellcode</a>
</div>
</div></body></html>
"""

CARD_MACRO = """\
{% macro card(a) %}
<div class="card {{ 'u' if (a.wettbewerb and a.bezahlt == False) else ('w' if a.wettbewerb else ('h' if a.score >= 60 else 'm')) }}">
  <div class="row">
    <a href="{{ a.quelle_url }}" class="ttl" target="_blank" rel="noopener">{{ a.titel }}</a>
    <div class="badges">
      {% if a.wettbewerb %}<span class="b wett">🏆 Wettbewerb</span>{% endif %}
      {% if a.wettbewerb and a.bezahlt == False %}<span class="b unpaid">⚠️ unbezahlt</span>{% elif a.wettbewerb and a.bezahlt %}<span class="b paid">💶 vergütet</span>{% endif %}
      {% if a.score >= 60 %}<span class="b sh">Score {{ a.score }}</span>
      {% elif a.score >= 30 %}<span class="b sm">Score {{ a.score }}</span>
      {% else %}<span class="b sl">Score {{ a.score }}</span>{% endif %}
      <span class="b src">{{ a.quelle }}</span>
    </div>
  </div>
  <div class="meta">
    {% if a.auftraggeber %}<span>🏛 {{ a.auftraggeber[:60] }}</span>{% endif %}
    {% if a.datum_veroeffentlicht %}<span>📅 {{ a.datum_veroeffentlicht }}</span>{% endif %}
    {% if a.frist %}<span>⏰ Frist: <strong>{{ a.frist }}</strong></span>{% endif %}
    {% if a.budget_hinweis %}<span>💶 {{ a.budget_hinweis }}</span>{% endif %}
    {% if a.land and a.land != 'DE' %}<span>🌍 {{ a.land }}</span>{% endif %}
  </div>
  {% if a.beschreibung %}<div class="desc">{{ a.beschreibung[:300] }}</div>{% endif %}
  {% if a.score_erklaerung %}<div class="why">{{ a.score_erklaerung|join(' · ') }}</div>{% endif %}
</div>
{% endmacro %}
"""


def generate_html(items: list, stats: dict) -> str:
    datum = datetime.now().strftime("%d.%m.%Y")
    ts = datetime.now().strftime("%d.%m.%Y %H:%M")

    # Unbezahlte Wettbewerbe: eigene, klar nachrangige Sektion ganz unten
    unbezahlt = sorted([a for a in items if a.wettbewerb and a.bezahlt is False], key=lambda x: -x.score)
    wettbewerbe = sorted([a for a in items if a.wettbewerb and a.bezahlt is not False], key=lambda x: -x.score)
    hochrelevant = sorted([a for a in items if not a.wettbewerb and a.score >= 60], key=lambda x: -x.score)
    mittel = sorted([a for a in items if not a.wettbewerb and 30 <= a.score < 60], key=lambda x: -x.score)

    ctx = dict(
        datum=datum, ts=ts,
        gesamt=stats["gesamt"],
        wett=len(wettbewerbe),
        hoch=len(hochrelevant),
        quellen=stats["quellen_count"],
        quellen_str=stats["quellen_str"],
        wettbewerbe=wettbewerbe[:25],
        hochrelevant=hochrelevant[:25],
        mittel=mittel[:25],
        unbezahlt=unbezahlt[:25],
    )

    if HAS_JINJA2:
        env = Environment()
        tmpl = env.from_string(CARD_MACRO + HTML_TEMPLATE)
        return tmpl.render(**ctx)
    else:
        # Fallback ohne Jinja2
        lines = [f"<html><body><h1>Architektur-Ausschreibungen {datum}</h1>"]
        for a in items:
            lines.append(f'<div style="border:1px solid #ccc;padding:10px;margin:8px 0">')
            lines.append(f'<h3><a href="{a.quelle_url}">{a.titel}</a></h3>')
            lines.append(f'<p>{a.auftraggeber} · {a.datum_veroeffentlicht} · Score: {a.score} · {a.quelle}</p>')
            if a.frist:
                lines.append(f'<p>⏰ Frist: {a.frist}</p>')
            lines.append('</div>')
        lines.append("</body></html>")
        return "\n".join(lines)


def generate_markdown(items: list, stats: dict) -> str:
    datum = datetime.now().strftime("%d.%m.%Y")
    lines = [
        f"# 🏛️ Architektur-Ausschreibungen DACH — {datum}",
        "",
        f"**Gefunden:** {stats['gesamt']} | **Wettbewerbe:** {sum(1 for a in items if a.wettbewerb)} | **Hohe Relevanz:** {sum(1 for a in items if a.score>=60)} | **Quellen:** {stats['quellen_count']}",
        "",
    ]

    def card_md(a):
        badges = []
        if a.wettbewerb:
            badges.append("🏆 Wettbewerb")
            if a.bezahlt is False:
                badges.append("⚠️ unbezahlt")
            elif a.bezahlt:
                badges.append("💶 vergütet")
        badges.append(f"Score: {a.score}")
        badges.append(a.quelle)

        meta = []
        if a.auftraggeber:
            meta.append(f"🏛 {a.auftraggeber[:60]}")
        if a.datum_veroeffentlicht:
            meta.append(f"📅 {a.datum_veroeffentlicht}")
        if a.frist:
            meta.append(f"⏰ **Frist: {a.frist}**")
        if a.budget_hinweis:
            meta.append(f"💶 {a.budget_hinweis}")

        return (
            f"### [{a.titel[:100]}]({a.quelle_url})\n"
            f"{' · '.join(meta)}\n"
            f"`{' · '.join(badges)}`\n"
            f"\n{a.beschreibung[:200] if a.beschreibung else ''}\n"
            f"\n---\n"
        )

    wettbewerbe = [a for a in items if a.wettbewerb and a.bezahlt is not False]
    unbezahlt = [a for a in items if a.wettbewerb and a.bezahlt is False]
    hoch = [a for a in items if not a.wettbewerb and a.score >= 60]
    mittel = [a for a in items if not a.wettbewerb and 30 <= a.score < 60]

    if wettbewerbe:
        lines.append("## 🏆 Planungswettbewerbe\n")
        for a in sorted(wettbewerbe, key=lambda x: -x.score)[:15]:
            lines.append(card_md(a))

    if hoch:
        lines.append("## ⭐ Hohe Relevanz\n")
        for a in sorted(hoch, key=lambda x: -x.score)[:20]:
            lines.append(card_md(a))

    if mittel:
        lines.append("## 📋 Mittlere Relevanz\n")
        for a in sorted(mittel, key=lambda x: -x.score)[:20]:
            lines.append(card_md(a))

    if unbezahlt:
        lines.append("## ⚠️ Unbezahlte Wettbewerbe (niedrige Priorität — ohne Vergütung)\n")
        for a in sorted(unbezahlt, key=lambda x: -x.score)[:15]:
            lines.append(card_md(a))

    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════════════
# CACHE
# ══════════════════════════════════════════════════════════════════════════════

def load_seen_ids(output_dir: Path) -> set:
    cache = output_dir / "seen_ids.json"
    if not cache.exists():
        return set()
    try:
        data = json.loads(cache.read_text())
        cutoff = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
        return {k for k, v in data.items() if v >= cutoff}
    except Exception:
        return set()


def save_seen_ids(output_dir: Path, items: list):
    cache = output_dir / "seen_ids.json"
    heute = datetime.now().strftime("%Y-%m-%d")
    existing = {}
    if cache.exists():
        try:
            existing = json.loads(cache.read_text())
        except Exception:
            pass
    for a in items:
        existing[a.id] = heute
    cache.write_text(json.dumps(existing, indent=2))


# ══════════════════════════════════════════════════════════════════════════════
# HAUPTPROGRAMM
# ══════════════════════════════════════════════════════════════════════════════

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Architektur-Ausschreibungs-Scanner")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--tage", type=int, help="Ausschreibungen der letzten N Tage")
    parser.add_argument("--min-score", type=int, help="Mindest-Score (default: aus config)")
    parser.add_argument("--format", choices=["html", "markdown", "beide", "json"], default=None)
    parser.add_argument("--nur-neu", action="store_true", help="Nur wirklich neue (nicht im Cache)")
    parser.add_argument("--dry-run", action="store_true", help="Nur stdout, kein Speichern")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    # Config
    config_path = Path(args.config)
    if not config_path.is_absolute():
        config_path = Path(__file__).parent / config_path
    cfg = load_config(str(config_path))

    tage = args.tage or cfg["ausgabe"]["tage_zurueck"]
    min_score = args.min_score or cfg["scoring"]["min_score"]
    fmt = args.format or cfg["ausgabe"]["format"]
    output_dir = Path(__file__).parent / cfg["ausgabe"]["output_dir"]
    output_dir.mkdir(exist_ok=True)

    log.info(f"🏛️  Architektur-Ausschreibungs-Scanner")
    log.info(f"   Zeitraum: letzte {tage} Tage | Min-Score: {min_score} | Format: {fmt}")

    # ── Quellen abfragen ──
    alle = []
    quellen_aktiv = []

    QUELLEN = [
        ("TED EU (Amtsblatt EU)", lambda: fetch_ted_eu(cfg, tage)),
        ("service.bund.de", lambda: fetch_service_bund(cfg)),
        ("wettbewerbe-aktuell.de", lambda: fetch_wettbewerbe_aktuell(cfg)),
        ("Architektenkammern", lambda: fetch_architektenkammern(cfg)),
        ("Österreich (via TED)", lambda: fetch_austria(cfg)),
    ]

    for name, fn in QUELLEN:
        try:
            ergebnisse = fn()
            if ergebnisse:
                alle.extend(ergebnisse)
                quellen_aktiv.append(f"{name} ({len(ergebnisse)})")
        except Exception as e:
            log.error(f"✗ {name}: {e}")
        time.sleep(0.3)

    log.info(f"📦 Roh: {len(alle)} Einträge aus {len(quellen_aktiv)} Quellen")

    # ── Deduplizieren ──
    seen_ids = set()
    unique = []
    for a in alle:
        if a.id not in seen_ids:
            seen_ids.add(a.id)
            unique.append(a)
    log.info(f"📦 Nach Dedup: {len(unique)}")

    # ── Datumsfilter ──
    grenze = datetime.now() - timedelta(days=tage)
    dated = []
    for a in unique:
        try:
            if datetime.strptime(a.datum_veroeffentlicht[:10], "%Y-%m-%d") >= grenze:
                dated.append(a)
        except (ValueError, TypeError):
            dated.append(a)
    log.info(f"📦 Nach Datum (≤ {tage} Tage): {len(dated)}")

    # ── Cache-Filter ──
    if args.nur_neu:
        seen = load_seen_ids(output_dir)
        dated = [a for a in dated if a.id not in seen]
        log.info(f"📦 Wirklich neu: {len(dated)}")

    # ── Scoring ──
    scored = [score_ausschreibung(a, cfg) for a in dated]
    # Bezahlte/unklare Wettbewerbe zuerst, dann alles nach Score.
    # Unbezahlte Wettbewerbe haben einen sehr niedrigen Score und landen dadurch unten.
    scored.sort(key=lambda a: (0 if (a.wettbewerb and a.bezahlt is not False) else 1, -a.score))

    # ── Score-Filter ──
    gefiltert = [a for a in scored if a.score >= min_score or a.wettbewerb]
    log.info(f"✅ Nach Score-Filter (≥{min_score}): {len(gefiltert)}")

    digest = gefiltert[:cfg["ausgabe"]["max_ergebnisse"]]

    stats = {
        "gesamt": len(scored),
        "quellen_count": len(quellen_aktiv),
        "quellen_str": " · ".join(quellen_aktiv) or "–",
    }

    # ── Ausgabe ──
    datum_str = datetime.now().strftime("%Y-%m-%d")

    if fmt in ("html", "beide"):
        html = generate_html(digest, stats)
        path = output_dir / f"digest-{datum_str}.html"
        if not args.dry_run:
            path.write_text(html, encoding="utf-8")
            # latest.html als echte Kopie schreiben (robust auf allen Dateisystemen,
            # inkl. gemounteten Ordnern, wo Symlinks scheitern können)
            latest = output_dir / "latest.html"
            try:
                if latest.exists() or latest.is_symlink():
                    latest.unlink()
            except OSError:
                pass
            try:
                latest.write_text(html, encoding="utf-8")
            except OSError as e:
                log.warning(f"latest.html konnte nicht geschrieben werden: {e}")
            log.info(f"💾 HTML: {path}")
        else:
            print(html[:500] + "\n[...gekürzt für dry-run...]")

    if fmt in ("markdown", "beide"):
        md = generate_markdown(digest, stats)
        path = output_dir / f"digest-{datum_str}.md"
        if not args.dry_run:
            path.write_text(md, encoding="utf-8")
            log.info(f"💾 Markdown: {path}")
        else:
            print(md[:1500] + "\n[...gekürzt...]")

    if fmt == "json":
        path = output_dir / f"digest-{datum_str}.json"
        data = {"stats": stats, "ausschreibungen": [asdict(a) for a in digest]}
        if not args.dry_run:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
            log.info(f"💾 JSON: {path}")

    if not args.dry_run:
        save_seen_ids(output_dir, digest)

    # ── Zusammenfassung ──
    wett = [a for a in digest if a.wettbewerb and a.bezahlt is not False]
    unbezahlt = [a for a in digest if a.wettbewerb and a.bezahlt is False]
    hoch = [a for a in digest if not a.wettbewerb and a.score >= 60]

    log.info("=" * 60)
    log.info(f"🏛️  SCAN ABGESCHLOSSEN")
    log.info(f"   Quellen: {len(quellen_aktiv)} | Gesamt: {len(scored)} | Digest: {len(digest)}")
    log.info(f"   Wettbewerbe: {len(wett)} | davon unbezahlt (abgewertet): {len(unbezahlt)} | Hohe Relevanz: {len(hoch)}")
    if wett:
        log.info("   🏆 Top-Wettbewerbe:")
        for a in wett[:3]:
            log.info(f"      · {a.titel[:65]}")
    if hoch:
        log.info("   ⭐ Top-Ausschreibungen:")
        for a in hoch[:5]:
            log.info(f"      · {a.titel[:65]} (Score: {a.score})")


if __name__ == "__main__":
    main()
