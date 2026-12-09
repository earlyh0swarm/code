#!/usr/bin/env bash
# Starter task bundle: bbn-omegab-dpg (omega_b h^2 from Cooke 2018 D/H, one d(p,g) rate per config).
#   run.sh run        D/H grid + posterior; writes /work/result.json and /work/bestfit.json
#   run.sh spotcheck  rerun contract (api.md section 7); writes /work/spotcheck.json
# config.yaml is a copy of configs/luna2020.yaml or configs/marcucci-theory.yaml.
# Env: H0E_DATA (/data), H0E_WORK (/work), H0E_SCRATCH (/tmp/h0e), H0E_BESTFIT,
#      H0E_OFFSET_SEED, H0E_PRYM_DIR (/opt/PRyMordial).
set -euo pipefail
MODE="${1:-run}"
B="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export H0E_DATA="${H0E_DATA:-/data}" H0E_SCRATCH="${H0E_SCRATCH:-/tmp/h0e}"
WORK="${H0E_WORK:-/work}"
PY="${PYTHON:-python3}"
mkdir -p "$H0E_SCRATCH" "$WORK"
export TMPDIR="$H0E_SCRATCH" NUMBA_CACHE_DIR="$H0E_SCRATCH/numba" OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}"
case "$MODE" in
  run)
    "$PY" "$B/bbn_omegab.py" run --config "$B/config.yaml" --out "$WORK" ;;
  spotcheck)
    BF="${H0E_BESTFIT:-$WORK/bestfit.json}"
    [ -f "$BF" ] || BF="$B/object.json"      # WS4 runner: payload at /bundle/object.json
    [ -f "$BF" ] || BF="$WORK/object.json"
    "$PY" "$B/bbn_omegab.py" spotcheck --config "$B/config.yaml" --bestfit "$BF" --out "$WORK/spotcheck.json" ;;
  *) echo "usage: run.sh run|spotcheck" >&2; exit 2 ;;
esac
