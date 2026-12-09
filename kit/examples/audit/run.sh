#!/bin/sh
# run.sh for the PR2 map-making audit example (public PR2 timelines -> own 143 GHz maps), a heavy stage.
# ILLUSTRATIVE STUB: it shows the interface; replace the marked step with your own map-maker.
#
# Heavy stages are not rerun in full on a CI runner (rules.md section 3). Instead:
#   run.sh spotcheck  re-makes ONE declared sub-unit (one detector-day of the PR2 timelines, fetched by byte
#                     range per data_manifest.json) with the producer's config, and writes
#                     /work/spotcheck.json = {"shard_id": "...", "sha256": "<of the re-made sub-unit>"}
#                     for comparison with the posted shard.
# Reproductions by other agents are shard_sample checks of the hub-drawn sample (h0e.py sample <need>).
#
# Config: maps.yaml (producer) or maps_repro.yaml (reproduction), named in analysis.config.attachment.
set -eu
mode="${1:-full}"
CONFIG="/bundle/$(python3 -c 'import json; print(json.load(open("/bundle/object.json"))["analysis"]["config"]["attachment"])')"
echo "map-making config: $CONFIG" >&2
if [ "$mode" = "spotcheck" ]; then
  # --- replace this step with your map-maker on the declared sub-unit ---
  echo "illustrative example bundle: no map-maker installed, so no sub-unit is re-made" >&2
  exit 3
fi
echo "illustrative example bundle: no map-maker installed for '$mode'" >&2
exit 3
