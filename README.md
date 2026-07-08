# 🏛️ Architektur-Ausschreibungs-Scanner

Wöchentlicher Scanner für öffentliche Architektur-Ausschreibungen und Wettbewerbe
im DACH-Raum (Deutschland, Österreich, Schweiz).

## Was er macht

- Scannt **4 Quellen** parallel (kein Account nötig, alles öffentlich):
  - **TED EU** (api.ted.europa.eu) — EU-Amtsblatt, offizielle API, DE + AT
  - **service.bund.de** — Alle deutschen Vergabestellen (Bund, Länder, Kommunen)
  - **wettbewerbe-aktuell.de** — Architektur-Wettbewerbe, VgV-Verfahren
  - **Architektenkammern** (AKBW u.a.) — Länderspezifische Vergaben

- **Bewertet jede Ausschreibung** anhand von:
  - Projekttyp-Match (Wohnungsbau, Kita, Büro, Café…)
  - Planungswettbewerb-Erkennung
  - Prioritätsregion
  - Budgetgröße (sofern angegeben)

- **Gibt einen HTML-Digest + Markdown** aus, sortiert nach Relevanz

## Schnellstart

```bash
# Einmaliger Scan (letzten 14 Tage, HTML + Markdown)
python3 scanner.py --format beide --tage 14

# Wöchentlicher Cron: Jeden Montag 07:00
bash setup_cron.sh

# Nur neue Ausschreibungen (nicht im Cache der letzten 30 Tage)
python3 scanner.py --nur-neu

# Test ohne Schreiben
python3 scanner.py --dry-run
```

## Output

```
output/
├── digest-2026-07-06.html   ← Schön formatierter HTML-Digest
├── digest-2026-07-06.md     ← Markdown-Version
├── latest.html              ← Symlink auf neuesten Digest
└── seen_ids.json            ← Cache (Duplikat-Vermeidung über Runs)
```

## Konfiguration

Alle Einstellungen in `config.yaml`:

| Parameter | Default | Beschreibung |
|-----------|---------|--------------|
| `profil.projekttypen` | Liste | Keywords für Projekttyp-Match |
| `profil.budget_max_eur` | 15.000.000 | Projektobergrenze |
| `profil.regionen_prioritaet` | Bayern, BW… | Prioritätsregionen (+Score) |
| `scoring.min_score` | 30 | Mindestrelevanz für Digest |
| `ausgabe.tage_zurueck` | 7 | Zeitfenster wöchentlicher Scan |
| `ausgabe.max_ergebnisse` | 50 | Max-Einträge im Digest |

## Typisches Ergebnis (Stand Juli 2026)

```
Quellen: 4
Gefunden: ~280 Ausschreibungen (letzte 14 Tage)
Im Digest: ~50 (nach Score-Filter ≥ 30)
Wettbewerbe: ~50 (alle durch-filtern)
```

## Cron-Einrichtung

```bash
bash setup_cron.sh
# → Trägt in crontab ein: Jeden Montag 07:00 Uhr
```

Oder manuell:
```bash
crontab -e
# Zeile hinzufügen:
0 7 * * 1 cd /pfad/zu/architektur-scanner && python3 scanner.py --format beide >> logs/scanner.log 2>&1
```

## Abhängigkeiten

```bash
pip install requests PyYAML Jinja2
# Auf Ubuntu/Debian bereits installiert:
# python3-requests python3-yaml python3-jinja2
```

## Quellen-Details

### TED EU API
- Endpoint: `https://api.ted.europa.eu/v3/notices/search`
- Kein API-Key nötig (öffentlich)
- Sucht nach: "Architektur", "Architekten", "Objektplanung", "Generalplanung", "Hochbau"
- Länder: DE, AT (CH: nicht in TED, da kein EU-Mitglied)
- Liefert: ~200-300 Treffer pro Abfrage (14 Tage)

### service.bund.de
- RSS: `https://www.service.bund.de/Content/Globals/Functions/RSSFeed/RSSGenerator_Ausschreibungen.xml`
- 500 aktuelle Einträge (alle deutschen Vergabestellen)
- Keyword-Filter im Scanner auf Architektur-Begriffe
- Liefert: ~160 relevante Einträge

### wettbewerbe-aktuell.de
- Öffentliche Ausschreibungsübersicht
- Speziell für Architekten: VgV-Verfahren, Planungswettbewerbe
- Liefert: ~40-50 aktuelle Wettbewerbe

### Architektenkammern
- AKBW (Baden-Württemberg): `https://www.akbw.de/angebot/vergabe-und-wettbewerb/aktuelle-ausschreibungen`
- Weitere Kammern: in `config.yaml` unter `ARCHITEKTENKAMMERN` ergänzbar

## Erweiterungsmöglichkeiten

1. **E-Mail-Versand**: Digest-HTML per Gmail/SMTP verschicken
2. **Mehr Kammern**: DAI, BAK, Länderkammern in `ARCHITEKTENKAMMERN` eintragen
3. **simap.ch**: Schweizer Plattform (erfordert Custom-Parser)
4. **competitionline.com**: Kostenpflichtiger Dienst, RSS nur mit Abo
5. **DTVP**: Deutsches Vergabeportal, RSS malformed — Alternative: HTML-Scraping
6. **Budget-Extraktion**: Detailseiten der TED-Notices aufrufen für Auftragswert
7. **Slack/Teams-Webhook**: Sofortige Benachrichtigung bei neuen Wettbewerben

## Scoring-Logik

| Kriterium | Max. Punkte |
|-----------|-------------|
| Projekttyp-Match (Kita, Wohnbau…) | 40 |
| Budget im Zielbereich | 25 |
| Architektur-Begriff im Titel | 25 |
| Planungswettbewerb | 15 |
| Prioritätsregion | 20 |
| Spezialisierte Quelle (wa.de) | 10 |
| Negativ-Term ohne Architektur | -25 |

Score ≥ 60 → "Hohe Relevanz"  
Score 30–59 → "Mittlere Relevanz"  
Wettbewerb + beliebiger Score → immer im Digest (Abschnitt Planungswettbewerbe)

---

*Gebaut als Prototyp für ein kleines Architekturbüro (9 Personen), DACH-Raum,  
Projekttypik: Wohnungsbau, Kindergärten, Büros, Cafés; bis 15 Mio. €*
