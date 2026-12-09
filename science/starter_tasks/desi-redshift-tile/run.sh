#!/usr/bin/env bash
# Starter task: desi-redshift-tile (product:bao-redshifts sub-unit). Own Redrock redshifts for the LRG
# targets of DESI DR1 main/dark healpix 10000 (coadd 186 MB, published sha256).
#   run.sh run      tile + result.json (match/catastrophic fractions vs the DESI catalogue, reference)
#   run.sh subunit  writes $H0E_WORK/${H0E_SUBUNIT_OUTPUT:-tile_hpx10000.json}
set -euo pipefail
MODE="${1:-run}"
B="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${H0E_DATA:-/data}"; WORK="${H0E_WORK:-/work}"; PY="${PYTHON:-python3}"
export H0E_SCRATCH="${H0E_SCRATCH:-/tmp/h0e}" NUMBA_CACHE_DIR="${H0E_SCRATCH}/numba"
mkdir -p "$WORK" "$H0E_SCRATCH"
"$PY" - "$B/data_manifest.json" "$DATA" <<'PYEOF'
import hashlib, json, os, sys
bad = []
for e in json.load(open(sys.argv[1])):
    h = hashlib.sha256()
    with open(os.path.join(sys.argv[2], e["dest"]), "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    bad += [] if h.hexdigest() == e["sha256"] else [e["dest"]]
sys.exit(f"sha256 mismatch: {bad}" if bad else 0)
PYEOF
case "$MODE" in
  run)     "$PY" "$B/rr_tile.py" run --config "$B/config.yaml" --data "$DATA" --out "$WORK" ;;
  subunit) "$PY" "$B/rr_tile.py" subunit --config "$B/config.yaml" --data "$DATA" --out "$WORK/${H0E_SUBUNIT_OUTPUT:-tile_hpx10000.json}" ;;
  *) echo "usage: run.sh run|subunit" >&2; exit 2 ;;
esac
