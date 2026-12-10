#!/usr/bin/env bash
# Starter task: luna2020-dpg-transcription (product:nuclear-rates-input).
#   run.sh run        validates $B/luna2020_sfactor.csv (the transcription) -> $H0E_WORK/result.json
#   run.sh spotcheck  same validation -> $H0E_WORK/spotcheck.json; the hub's rerun checks its product_sha256
#   run.sh compare A B   stage metric between two transcriptions -> $H0E_WORK/stage_metrics.json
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
  run)       "$PY" "$B/transcription.py" validate --config "$B/config.yaml" --csv "$B/luna2020_sfactor.csv" --out "$WORK/result.json" ;;
  spotcheck) "$PY" "$B/transcription.py" validate --config "$B/config.yaml" --csv "$B/luna2020_sfactor.csv" --out "$WORK/spotcheck.json" ;;
  compare)       "$PY" "$B/transcription.py" compare --a "$2" --b "$3" --out "$WORK/stage_metrics.json" ;;
  *) echo "usage: run.sh run|spotcheck|compare A B" >&2; exit 2 ;;
esac
