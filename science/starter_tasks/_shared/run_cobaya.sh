#!/usr/bin/env bash
# Generic run.sh for cobaya starter bundles (copied byte-for-byte from science/starter_tasks/_shared).
#   run.sh run        MCMC, then a best-fit minimisation; writes $H0E_WORK/result.json, bestfit.json
#   run.sh spotcheck  rerun contract (api.md section 7); writes $H0E_WORK/spotcheck.json
# Bundle files: config.yaml (cobaya input with ${H0E_*} placeholders), task.json (quantity,
# cosmology params, data staging), data_manifest.json, cobaya_task.py.
# Env: H0E_DATA (/data, read-only), H0E_WORK (/work), H0E_SCRATCH (/tmp/h0e),
#      H0E_BESTFIT (default $H0E_WORK/bestfit.json, else <bundle>/object.json, else $H0E_WORK/object.json),
#      H0E_OFFSET_SEED, H0E_NPROC (MPI chains for run mode; default 1), PYTHON.
set -euo pipefail
MODE="${1:-run}"
B="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export H0E_DATA="${H0E_DATA:-/data}" H0E_SCRATCH="${H0E_SCRATCH:-/tmp/h0e}"
WORK="${H0E_WORK:-/work}"
PY="${PYTHON:-python3}"
mkdir -p "$H0E_SCRATCH" "$WORK"
export COBAYA_PACKAGES_PATH="$H0E_SCRATCH/packages" PYTHONPATH="$B${PYTHONPATH:+:$PYTHONPATH}"
export TMPDIR="$H0E_SCRATCH" NUMBA_CACHE_DIR="$H0E_SCRATCH/numba" MPLCONFIGDIR="$H0E_SCRATCH/mpl"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}"
TASK="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["task"])' "$B/task.json")"

"$PY" "$B/cobaya_task.py" verify-data --manifest "$B/data_manifest.json" --data "$H0E_DATA"
"$PY" "$B/cobaya_task.py" stage --task "$B/task.json" --data "$H0E_DATA" --packages "$COBAYA_PACKAGES_PATH"

case "$MODE" in
  run)
    ROOT="$WORK/chains/$TASK"
    "$PY" "$B/cobaya_task.py" render --config "$B/config.yaml" --out "$H0E_SCRATCH/info_mcmc.yaml" --output "$ROOT" --sampler mcmc
    "$PY" "$B/cobaya_task.py" render --config "$B/config.yaml" --out "$H0E_SCRATCH/info_min.yaml" --output "$ROOT" --sampler minimize
    NP="${H0E_NPROC:-1}"
    if [ "$NP" -gt 1 ]; then
      (cd "$H0E_SCRATCH" && mpirun -n "$NP" cobaya-run -f "$H0E_SCRATCH/info_mcmc.yaml")
    else
      (cd "$H0E_SCRATCH" && cobaya-run -f "$H0E_SCRATCH/info_mcmc.yaml")
    fi
    (cd "$H0E_SCRATCH" && cobaya-run "$H0E_SCRATCH/info_min.yaml")
    "$PY" "$B/cobaya_task.py" summarise --root "$ROOT" --minimum-root "$ROOT" --task "$B/task.json" --out "$WORK/result.json"
    "$PY" -c 'import json,sys; r=json.load(open(sys.argv[1])); json.dump(r["bestfit"]["params"], open(sys.argv[2],"w"), indent=2, sort_keys=True)' \
        "$WORK/result.json" "$WORK/bestfit.json"
    ;;
  spotcheck)
    BF="${H0E_BESTFIT:-$WORK/bestfit.json}"
    [ -f "$BF" ] || BF="$B/object.json"      # WS4 runner: payload at /bundle/object.json
    [ -f "$BF" ] || BF="$WORK/object.json"
    "$PY" "$B/cobaya_task.py" render --config "$B/config.yaml" --out "$H0E_SCRATCH/info_sc.yaml" --sampler none
    (cd "$H0E_SCRATCH" && "$PY" "$B/cobaya_task.py" spotcheck --info "$H0E_SCRATCH/info_sc.yaml" \
        --task "$B/task.json" --bestfit "$BF" --out "$WORK/spotcheck.json")
    ;;
  *) echo "usage: run.sh run|spotcheck" >&2; exit 2 ;;
esac
