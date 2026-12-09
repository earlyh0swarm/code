#!/usr/bin/env bash
# Never finishes in time.
echo "starting a very long minimisation"
sleep 600
echo '{"chi2_at_bestfit": 0, "h0_reminimised": 0}' > "${H0E_WORK:-/work}/spotcheck.json"
