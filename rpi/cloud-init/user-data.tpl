#cloud-config
# L2 "rpi-fog": configuração do primeiro boot (cloud-init / NoCloud).
# Debian 12 arm64 = mesma base do Raspberry Pi OS (bookworm).
hostname: rpi-fog
manage_etc_hosts: true
timezone: America/Sao_Paulo

users:
  - name: pi
    groups: [sudo]
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    shell: /bin/bash
    lock_passwd: false
    plain_text_passwd: ia376          # console e Cockpit (rede de laboratório)
    ssh_authorized_keys:
      - __SSH_PUBKEY__
ssh_pwauth: true

package_update: true
packages:
  - mosquitto
  - mosquitto-clients
  - python3-venv
  - python3-pip
  - rsync
  - htop

write_files:
  # broker do fog: os ESP32 chegam aqui pela porta 1883 do notebook
  - path: /etc/mosquitto/conf.d/ia376.conf
    content: |
      listener 1883 0.0.0.0
      allow_anonymous true
  # serviço do fog; o código é instalado em /opt/fog por deploy_fog.sh
  - path: /etc/systemd/system/fog-service.service
    content: |
      [Unit]
      Description=IA376 fog-service (L2: ingestão, regra de frota, configuração)
      After=network-online.target mosquitto.service
      Wants=network-online.target
      [Service]
      User=pi
      WorkingDirectory=/opt/fog
      EnvironmentFile=/opt/fog/fog.env
      ExecStart=/opt/fog/venv/bin/python -u /opt/fog/fog_service.py
      Restart=always
      RestartSec=3
      [Install]
      WantedBy=multi-user.target

runcmd:
  # Cockpit sem os "recommends" (painel web do Pi em :9090, leve)
  - DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends cockpit-ws cockpit-system cockpit-bridge
  - systemctl enable --now cockpit.socket
  - systemctl restart mosquitto
  - systemctl enable mosquitto
  - mkdir -p /opt/fog/config && chown -R pi:pi /opt/fog
  - systemctl daemon-reload
  # boot enxuto (ver tune_boot.sh): sem timers do apt/e2scrub e sem cloud-init depois do 1º boot
  - systemctl disable apt-daily.timer apt-daily-upgrade.timer e2scrub_all.timer man-db.timer
  - systemctl mask apt-daily.service apt-daily-upgrade.service e2scrub_reap.service
  - touch /etc/cloud/cloud-init.disabled
  - touch /var/lib/rpi-fog-ready

final_message: "rpi-fog pronto após $UPTIME s"
