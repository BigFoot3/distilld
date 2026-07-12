#!/bin/bash
# Expérience distilld : les schémas minés sur trafic mock tiennent-ils face
# à du trafic réellement généré par LLM (claude-haiku) ?
# Protocole : baseline mock (graine 42) -> trafic live à travers le proxy
# (validation shadow contre les schémas mock) -> report comparatif ->
# re-mine des logs live dans un store séparé -> diff des schémas.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=venv/bin/python

# Clé API requise pour l'étape live (chargée depuis .env si présent)
if [ -f .env ]; then set -a; . ./.env; set +a; fi
if [ -z "${ANTHROPIC_API_KEY:-}" ]; then
    echo "Erreur : ANTHROPIC_API_KEY absente (.env). Arrêt." >&2
    exit 1
fi

echo "=== 1. Purge des logs, store réinitialisé ==="
rm -f store/logs/*.jsonl
printf '{\n  "schemas": {}\n}\n' > store/schemas.json

echo "=== 2. Baseline mock (graine 42) + mine ==="
$PY cli.py demo
$PY cli.py mine
$PY - <<'EOF'
import json, sys
schemas = json.load(open("store/schemas.json"))["schemas"]
promus = [n for n, e in schemas.items() if e["statut"] == "promu"]
if len(promus) != 6:
    sys.exit(f"Baseline non reproduite : {len(promus)} schémas promus au lieu de 6. Arrêt.")
print(f"Baseline OK : {len(promus)} schémas promus.")
EOF

echo "=== 3. Sauvegarde des logs mock de référence ==="
rm -rf experiment/logs_mock experiment/logs_live
mkdir -p experiment/logs_mock
cp store/logs/exchanges.jsonl experiment/logs_mock/

echo "=== 4. Trafic live (50 échanges, validation shadow contre les schémas mock) ==="
rm -f store/logs/*.jsonl
$PY cli.py demo --live
mkdir -p experiment/logs_live
cp store/logs/*.jsonl experiment/logs_live/

echo ""
echo "=== 5. Report mock vs live ==="
$PY cli.py report experiment/logs_mock experiment/logs_live

echo ""
echo "=== 6. Re-mine des logs live (store séparé) + diff des schémas + coût API ==="
$PY experiment/mine_and_diff.py
