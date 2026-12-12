#!/bin/sh
# run.sh for the Planck headline chain examples (band powers -> likelihood -> H0).
# ILLUSTRATIVE STUB: it shows the interface the spot-check rerun expects (api.md section 7); replace the
# marked step with your own pipeline before you submit anything to a public relay.
#
#   run.sh full       run the analysis described by this stage's config
#   run.sh spotcheck  write /work/spotcheck.json = {"chi2_at_bestfit": <float>, "h0_reminimised": <float>}:
#                     the chi2 at analysis.bestfit.params, and H0 after re-minimising the cosmology parameters
#                     only (nuisances fixed at the best fit), starting from bestfit + the H0E_OFFSET_SEED offset.
#                     The hub compares h0_reminimised with analysis.bestfit.params["H0"] (or 100*h), so list H0
#                     there even when it is derived (e.g. you sample theta_MC); without it the rerun is bad_bundle.
#
# Each stage names its own config in analysis.config.attachment (bandpowers.yaml, likelihood.yaml, h0.yaml);
# the rerun mounts the bundle at /bundle with the payload in /bundle/object.json, data read-only at /data.
set -eu
mode="${1:-full}"
CONFIG="/bundle/$(python3 -c 'import json; print(json.load(open("/bundle/object.json"))["analysis"]["config"]["attachment"])')"
echo "stage config: $CONFIG" >&2
if [ "$mode" = "spotcheck" ]; then
  # --- replace this step with your pipeline: evaluate chi2 at the best fit, then re-minimise ---
  echo "illustrative example bundle: no pipeline installed, so no spot check is computed" >&2
  exit 3
fi
echo "illustrative example bundle: no pipeline installed for '$mode'" >&2
exit 3
