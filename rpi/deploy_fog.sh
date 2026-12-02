#!/usr/bin/env bash
# Instala/atualiza o software do L2 dentro do rpi-fog e reinicia os serviços:
#   - fog-service (rpi/fog/ + common/payload.py)  -> /opt/fog
#   - ponte do Mosquitto para a nuvem (rpi/mosquitto/bridge.conf)
#   - controle do enlace com a nuvem (rpi/wan.sh -> /usr/local/bin/wan)
#
#   bash rpi/deploy_fog.sh
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
KEY="$HERE/.ssh/id_rpi"
OPTS=(-i "$KEY" -p 2222 -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$HERE/.ssh/known_hosts")
SSH=(ssh "${OPTS[@]}" pi@localhost)
RSYNC=(rsync -az -e "ssh ${OPTS[*]}")

[ -f "$KEY" ] || { echo "ERRO: chave $KEY não existe; rode antes rpi/start_rpi.sh" >&2; exit 1; }

echo "aguardando o rpi-fog..."
until "${SSH[@]}" -o ConnectTimeout=5 test -f /var/lib/rpi-fog-ready 2>/dev/null; do
  sleep 10; printf "."
done
echo " ok"

"${RSYNC[@]}" "$HERE/fog/fog_service.py" "$HERE/fog/requirements.txt" "$ROOT/common/payload.py" \
  "$HERE/fog.env" pi@localhost:/opt/fog/
"${RSYNC[@]}" "$ROOT/infra/config/node_config.json" pi@localhost:/opt/fog/config/
"${RSYNC[@]}" "$HERE/fog/vscode/" pi@localhost:/opt/fog/.vscode/     # depuração pelo VS Code Remote-SSH
"${RSYNC[@]}" "$HERE/mosquitto/bridge.conf" "$HERE/wan.sh" pi@localhost:/tmp/

"${SSH[@]}" bash -s <<'EOF'
set -e
sudo install -m 644 /tmp/bridge.conf /etc/mosquitto/conf.d/bridge.conf
sudo install -m 755 /tmp/wan.sh /usr/local/bin/wan
sudo systemctl restart mosquitto
cd /opt/fog
if [ ! -x venv/bin/python ]; then
  echo "criando venv (primeira vez; emulado, leva alguns minutos)"
  python3 -m venv venv
fi
venv/bin/pip install -q -r requirements.txt
sudo systemctl enable --now fog-service
sudo systemctl restart fog-service
sleep 3
systemctl --no-pager --lines=6 status mosquitto fog-service || true
EOF
echo "L2 implantado. Logs: sudo journalctl -fu fog-service   ·   enlace: wan status"
