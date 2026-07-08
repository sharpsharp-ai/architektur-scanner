#!/bin/bash
# ============================================================
# Architektur-Ausschreibungs-Scanner — Cron-Einrichtung
# Führt wöchentlichen Scan jeden Montag um 07:00 Uhr aus
# ============================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$(which python3)"
LOG_DIR="$SCRIPT_DIR/logs"

mkdir -p "$LOG_DIR"

# Cron-Eintrag: Jeden Montag 07:00 Uhr
CRON_LINE="0 7 * * 1 cd $SCRIPT_DIR && $PYTHON scanner.py --format beide >> $LOG_DIR/scanner.log 2>&1"

# Prüfen ob bereits vorhanden
EXISTING=$(crontab -l 2>/dev/null | grep "architektur-scanner")

if [ -z "$EXISTING" ]; then
    (crontab -l 2>/dev/null; echo "$CRON_LINE") | crontab -
    echo "✅ Cron-Job eingerichtet:"
    echo "   $CRON_LINE"
else
    echo "ℹ️  Cron-Job bereits vorhanden:"
    echo "   $EXISTING"
fi

echo ""
echo "📋 Aktueller Crontab:"
crontab -l | grep -v "^#"

echo ""
echo "🧪 Test-Lauf starten? (Ja/nein)"
read -r antwort
if [[ "$antwort" =~ ^[Jj] ]]; then
    cd "$SCRIPT_DIR" && "$PYTHON" scanner.py --format beide --tage 14
fi
