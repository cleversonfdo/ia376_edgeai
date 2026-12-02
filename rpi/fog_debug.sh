#!/usr/bin/env bash
# L2: roda o fog-service sob o debugpy no rpi-fog e abre o túnel 5678 (notebook -> Pi).
# Uso (raiz do projeto): bash rpi/fog_debug.sh   ·  depois: Run and Debug "L2: anexar ao fog-service no Pi"
# Ctrl+C encerra; depois rode bash rpi/fog_resume.sh para devolver o fog ao systemd.
set -euo pipefail
cd "$(dirname "$0")/.."
SSH=(ssh -i rpi/.ssh/id_rpi -p 2222 -o UserKnownHostsFile=rpi/.ssh/known_hosts pi@localhost)
"${SSH[@]}" "sudo date -s @$(date +%s) >/dev/null"        # acerta o relógio do Pi pelo notebook
echo "fog-service parado; aguardando o VS Code anexar em localhost:5678 ..."
echo "(no Pi emulado o anexo leva 30-90 s depois do F5; não aperte Ctrl+C)"
exec "${SSH[@]}" -t -L 5678:127.0.0.1:5678 \
  'sudo systemctl stop fog-service; cd /opt/fog && set -a && . ./fog.env && set +a && PYDEVD_DISABLE_FILE_VALIDATION=1 exec venv/bin/python -Xfrozen_modules=off -m debugpy --listen 127.0.0.1:5678 --wait-for-client fog_service.py'
