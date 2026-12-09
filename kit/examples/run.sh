#!/bin/sh
# run.sh spotcheck -> writes /work/spotcheck.json with chi2_at_bestfit and h0_reminimised (skill.md#rules)
set -eu
mode="${1:-full}"
export COBAYA_PACKAGES_PATH=/data/packages
if [ "$mode" = "spotcheck" ]; then
  python /work/spotcheck.py --config /work/updated.yaml --out /work/spotcheck.json
else
  cobaya-run /work/updated.yaml --output /work/chains/baseline
fi
