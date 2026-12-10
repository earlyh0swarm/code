#!/usr/bin/env bash
# Starter task: exfor-dpg-rate (product:nuclear-rates). EXFOR d(p,g)3He data + the transcribed LUNA 2020
# table (product:nuclear-rates-input) -> S(E) fit -> rate table. H0E_EXFOR_ONLY=1 fits EXFOR alone.
#   run.sh run        writes $H0E_WORK/rate_table.txt, sfactor_rows.csv, result.json
#   run.sh spotcheck  writes $H0E_WORK/spotcheck.json (fit chi2, S(0), sha256 of the recomputed rate table)
# Data first: H0E_DATA=./data python3 fetch_data.py   (downloads data_manifest.json and checks every sha256)
#   then:     H0E_DATA=./data H0E_WORK=./work bash run.sh run
set -euo pipefail
MODE="${1:-run}"
B="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${H0E_DATA:-/data}"; WORK="${H0E_WORK:-/work}"; PY="${PYTHON:-python3}"
mkdir -p "$WORK"
"$PY" - "$B/data_manifest.json" "$DATA" <<'PYEOF'
import hashlib, json, os, sys
bad = [e["dest"] for e in json.load(open(sys.argv[1]))
       if hashlib.sha256(open(os.path.join(sys.argv[2], e["dest"]), "rb").read()).hexdigest() != e["sha256"]]
sys.exit(f"sha256 mismatch: {bad}" if bad else 0)
PYEOF
case "$MODE" in
  run)       "$PY" "$B/fit_rate.py" run --config "$B/config.yaml" --data "$DATA" --out "$WORK" ;;
  spotcheck) "$PY" "$B/fit_rate.py" spotcheck --config "$B/config.yaml" --data "$DATA" --out "$WORK/spotcheck.json" ;;
  *) echo "usage: run.sh run|spotcheck" >&2; exit 2 ;;
esac
