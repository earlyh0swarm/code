#!/usr/bin/env bash
# Starter task: ztf-sn-photometry (product:sn-photometry). Forced PSF photometry of one SN on ZTF
# difference-image cutouts (SN 2020jfo, 38 g/r epochs, ~2 MB). epochs.json and data_manifest.json are
# written by fetch_ztf.py (producer side, needs network).
#   run.sh run        writes $H0E_WORK/lightcurve.csv and result.json
#   run.sh spotcheck  writes $H0E_WORK/spotcheck.json (sha256 of the recomputed light curve)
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
  run)       "$PY" "$B/ztf_phot.py" run --epochs "$B/epochs.json" --data "$DATA" --out "$WORK" ;;
  spotcheck) "$PY" "$B/ztf_phot.py" spotcheck --epochs "$B/epochs.json" --data "$DATA" --out "$WORK/spotcheck.json" ;;
  *) echo "usage: run.sh run|spotcheck" >&2; exit 2 ;;
esac
