#!/usr/bin/env bash
# L2: devolve o fog-service ao systemd depois da depuração.
set -euo pipefail
cd "$(dirname "$0")/.."
ssh -i rpi/.ssh/id_rpi -p 2222 -o UserKnownHostsFile=rpi/.ssh/known_hosts pi@localhost \
  'pkill -f "debugpy.*fog_service.py" || true; sudo systemctl start fog-service; systemctl is-active fog-service'
