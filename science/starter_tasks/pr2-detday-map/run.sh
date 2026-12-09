#!/usr/bin/env bash
# Starter task (audit track): pr2-detday-map. PR2 HFI timelines -> single-detector binned map tile.
#   run.sh run      full map of the extract + tile + result.json in $H0E_WORK
#   run.sh subunit  writes $H0E_WORK/${H0E_SUBUNIT_OUTPUT:-tile.npy} (the sub-unit the rerun runner hashes)
# Data come from data_manifest.json; byte-range entries ("range") hold the raw rows of one FITS HDU.
set -euo pipefail
MODE="${1:-run}"
B="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${H0E_DATA:-/data}"; WORK="${H0E_WORK:-/work}"; PY="${PYTHON:-python3}"
mkdir -p "$WORK"
"$PY" - "$B/data_manifest.json" "$DATA" <<'PYEOF'
import hashlib, json, os, sys
bad = []
for e in json.load(open(sys.argv[1])):
    h = hashlib.sha256()
    with open(os.path.join(sys.argv[2], e["dest"]), "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != e["sha256"]:
        bad.append(e["dest"])
sys.exit(f"sha256 mismatch: {bad}" if bad else 0)
PYEOF
case "$MODE" in
  run)     "$PY" "$B/mapmaker.py" run --config "$B/config.yaml" --data "$DATA" --out "$WORK" ;;
  subunit) "$PY" "$B/mapmaker.py" subunit --config "$B/config.yaml" --data "$DATA" --out "$WORK/${H0E_SUBUNIT_OUTPUT:-tile.npy}" ;;
  *) echo "usage: run.sh run|subunit" >&2; exit 2 ;;
esac
