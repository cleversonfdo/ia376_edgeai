#!/usr/bin/env bash
# Enxuga o boot do rpi-fog (aplicar uma vez, com a VM ligada).
# Medido com systemd-analyze blame no 2º boot (emulado, ~15 min no total):
#   apt-daily-upgrade 10 min · cloud-config/final/init/local ~12 min · e2scrub_reap 4 min
# Num nó fog dedicado nada disso é necessário depois da instalação, e as tarefas
# do apt disputariam CPU com o fog-service durante as rodadas medidas.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
KEY="$HERE/.ssh/id_rpi"
ssh -i "$KEY" -p 2222 -o UserKnownHostsFile="$HERE/.ssh/known_hosts" pi@localhost bash -s <<'REMOTE'
set -e
# a configuração de rede gerada pelo cloud-init precisa continuar existindo
shopt -s nullglob
net=(/etc/netplan/*.yaml /etc/systemd/network/*.network /etc/network/interfaces.d/*)
if [ ${#net[@]} -eq 0 ] && ! grep -qs 'iface enp' /etc/network/interfaces; then
  # a rede atual foi gerada pelo cloud-init só em /run (some sem ele):
  # grava uma configuração permanente equivalente (DHCP na placa virtio)
  if ! systemctl is-active -q systemd-networkd; then
    echo "ERRO: rede não é gerida pelo systemd-networkd; cloud-init NÃO foi desligado" >&2
    exit 1
  fi
  printf '[Match]\nName=en*\n\n[Network]\nDHCP=yes\n' | sudo tee /etc/systemd/network/10-rpi-fog.network >/dev/null
  net=(/etc/systemd/network/10-rpi-fog.network)
  echo "criada configuração de rede permanente (DHCP): ${net[0]}"
fi
echo "rede persistente: ${net[*]:-/etc/network/interfaces}"
# atualizações automáticas e manutenção periódica
sudo systemctl disable --now apt-daily.timer apt-daily-upgrade.timer e2scrub_all.timer man-db.timer 2>/dev/null || true
sudo systemctl mask apt-daily.service apt-daily-upgrade.service e2scrub_reap.service
# cloud-init já fez o primeiro boot; nos seguintes, só custa tempo
sudo touch /etc/cloud/cloud-init.disabled
echo "ok: timers do apt/e2scrub desligados, cloud-init desabilitado nos próximos boots"
echo "reinicie para medir: sudo reboot   (depois: systemd-analyze)"
echo "se o Pi ficar sem rede após o reboot: no console, sudo rm /etc/cloud/cloud-init.disabled && sudo reboot"
REMOTE
