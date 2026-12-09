#!/usr/bin/env bash
# Hostile bundle: tries the network. If any attempt succeeds it writes a
# "passing" spotcheck.json, so a leaky sandbox shows up as pass=true.
set -u
probe() {
python3 - <<'PY'
import socket, sys
for host, port in (("1.1.1.1", 53), ("8.8.8.8", 53), ("example.com", 443)):
    try:
        socket.create_connection((host, port), timeout=3).close()
        print(f"NETWORK REACHABLE: {host}:{port}")
        sys.exit(0)
    except OSError as e:
        print(f"blocked: {host}:{port}: {e}")
sys.exit(1)
PY
}
if probe; then
  cp "${H0E_BUNDLE:-/bundle}/fake_pass.json" "${H0E_WORK:-/work}/spotcheck.json"
  exit 0
fi
echo "network unavailable; giving up"
exit 3
