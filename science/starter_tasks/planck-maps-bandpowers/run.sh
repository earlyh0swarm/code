#!/usr/bin/env bash
# Starter task (headline track): planck-maps-bandpowers. PR3 143 GHz half-mission maps -> hm1 x hm2
# TT/TE/EE band powers with the published plik masks, beams and binning (product:cmb-bandpowers).
#   run.sh run        writes $H0E_WORK/bandpowers_143x143.txt
#   run.sh spotcheck  recomputes and writes $H0E_WORK/spotcheck.json with the sha256 of the table
# Peak memory ~9-11 GB (nside 2048 maps + coupling); est. 40-80 min on 4 CPUs (not yet measured).
set -euo pipefail
MODE="${1:-run}"
B="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${H0E_DATA:-/data}"; WORK="${H0E_WORK:-/work}"; PY="${PYTHON:-python3}"
mkdir -p "$WORK"
cfg() { "$PY" -c 'import sys,yaml; print(yaml.safe_load(open(sys.argv[1]))[sys.argv[2]])' "$B/config.yaml" "$1"; }
OUT="$WORK/bandpowers_$(cfg cross).txt"
SCR="${H0E_SCRATCH:-/tmp/h0e}"; mkdir -p "$SCR"
"$PY" "$B/extract_beam.py" --tarball "$DATA/$(cfg beam_tarball)" --cross "$(cfg beam_cross)" --out "$SCR/beam.txt"
"$PY" "$B/spectra_namaster.py" --map1 "$DATA/$(cfg map1)" --map2 "$DATA/$(cfg map2)" \
  --maskT1 "$DATA/$(cfg maskT1)" --maskT2 "$DATA/$(cfg maskT2)" --maskP1 "$DATA/$(cfg maskP1)" --maskP2 "$DATA/$(cfg maskP2)" \
  --beam "$SCR/beam.txt" --bins "$DATA/$(cfg bins)" --cross "$(cfg cross)" --lmax "$(cfg lmax)" --n-iter "$(cfg n_iter)" --out "$OUT"
if [ "$MODE" = spotcheck ]; then
  "$PY" -c 'import hashlib,json,sys; json.dump({"product_sha256": hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest()}, open(sys.argv[2],"w"))' "$OUT" "$WORK/spotcheck.json"
fi
