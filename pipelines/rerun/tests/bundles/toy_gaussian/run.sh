#!/usr/bin/env bash
# Toy bundle: analytic Gaussian likelihood. Usage: run.sh spotcheck
set -euo pipefail
[ "${1:-}" = "spotcheck" ] || { echo "usage: run.sh spotcheck" >&2; exit 2; }
exec python3 "${H0E_BUNDLE:-/bundle}/spotcheck.py"
