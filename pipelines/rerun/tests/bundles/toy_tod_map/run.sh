#!/usr/bin/env bash
# Toy cmb-maps product bundle. `run.sh subunit` rebuilds one detector-day
# map tile from raw TOD; the full product would loop over all detector-days.
set -euo pipefail
case "${1:-}" in
  subunit) exec python3 "${H0E_BUNDLE:-/bundle}/mapmaker.py" ;;
  *) echo "usage: run.sh subunit" >&2; exit 2 ;;
esac
