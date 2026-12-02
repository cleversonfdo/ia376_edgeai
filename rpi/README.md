# L2 — `rpi-fog`: o "Raspberry Pi" como máquina virtual arm64

O nó fog é um dispositivo próprio: uma VM QEMU **arm64** (CPU Cortex‑A72,
4 vCPU, 4 GB, como um Pi 4) com **Debian 12**, a mesma base do Raspberry Pi
OS. Tem hostname, usuário `pi`, SSH, painel web (Cockpit) e serviços systemd.

```
ESP32 (L1) ──Wi‑Fi──▶ notebook:1883 ──▶ rpi-fog (L2)
                                          mosquitto ◀──▶ fog-service (regra de frota)
                                          │ ponte MQTT, QoS 1, fila em disco
                                          ▼ 10.0.2.2:1884
                        notebook, Docker (L3): cloud-broker → cloud-ingest → InfluxDB → Grafana
```

| No rpi-fog | Função |
|---|---|
| `mosquitto` | broker dos nós (porta 1883) e **ponte para a nuvem** (`/etc/mosquitto/conf.d/bridge.conf`) |
| `fog-service` (systemd) | decodifica as features, aplica a regra de frota, publica a configuração dos nós e entrega `ia376/<m>/fogdata` ao broker local, **sem esperar a nuvem** |
| `wan` | simula o enlace com a nuvem: `wan status \| up \| down \| degrade <ms> [perda_%]` |
| Cockpit (`:9090`) | painel do Pi: CPU, RAM, serviços, logs, terminal |

O fog não conhece o banco da nuvem. Se o enlace cair, a ponte guarda as
mensagens em fila e entrega quando ele volta. Os pontos levam o horário de
chegada ao fog, então a linha do tempo no Grafana fica completa.

Os ESP32 **não precisam ser regravados**: continuam usando o IP do notebook,
cuja porta 1883 é repassada para a VM.

## 1–2. Pré‑requisitos (uma vez)

```bash
sudo apt install -y qemu-system-arm qemu-efi-aarch64 qemu-utils cloud-image-utils tmux
mkdir -p ~/Documents/projeto_final/rpi/images && cd ~/Documents/projeto_final/rpi/images
wget https://cloud.debian.org/images/cloud/bookworm/latest/debian-12-genericcloud-arm64.qcow2
```

## 3. Subir

```bash
cd ~/Documents/projeto_final/infra && docker compose up -d --build --remove-orphans && cd ..   # nuvem (L3)
tmux new -s rpi bash rpi/start_rpi.sh                                                        # fog (L2)
```

- Console do Pi: login `pi` / `ia376`. Para sair do tmux sem desligar o Pi: **Ctrl‑B** e depois **D**. Para voltar: `tmux attach -t rpi`.
- Para desligar: `sudo poweroff` no console. Evite Ctrl‑A X, porque desliga sem fechar os arquivos.
- O **primeiro boot** instala pacotes sob emulação e leva horas. Se o console parar em `Press Enter to continue.`, aperte Enter. Depois rode `bash rpi/tune_boot.sh` uma vez: os boots seguintes levam ~6 min.

## 4. Implantar ou atualizar o L2 (outro terminal)

```bash
bash rpi/deploy_fog.sh
```
Copia `rpi/fog/`, `common/payload.py`, a configuração dos nós, a ponte e o `wan`,
e reinicia `mosquitto` e `fog-service`. Rode de novo sempre que alterar algo em
`rpi/` ou em `infra/config/node_config.json`.

## 5. Conferir

```bash
ssh -i rpi/.ssh/id_rpi -p 2222 pi@localhost          # entrar no Pi
  systemctl is-active mosquitto fog-service
  wan status                                          # ponte para a nuvem: 1 = conectada
  sudo journalctl -fu fog-service                     # decisões da frota
  mosquitto_sub -t 'ia376/+/status' -v                # nós conectados ao Pi
```
- **Cockpit:** https://localhost:9090 (`pi` / `ia376`). O certificado é autoassinado; aceite o aviso do navegador.
- **Grafana (L3):** http://localhost:3000. O painel "Latência" mostra aquisição→fog e fog→nuvem; "Enlace fog → nuvem" mostra o estado da ponte.

## 6. Teste de resiliência do enlace L2 → L3

No Pi, durante uma rodada:
```bash
wan down            # nuvem inalcançável (só a porta 1884; ESP32 e SSH seguem normais)
wan degrade 300 5   # ou: enlace ruim, +300 ms e 5 % de perda
wan up              # volta ao normal
```
Esperado: o fog continua decidindo; o Grafana para de receber durante a queda,
e o painel do enlace fica vermelho. Na volta, o trecho é preenchido com os
mesmos horários, e `lat_fog_to_cloud_ms` mostra quanto cada ponto esperou na fila.
O estado da ponte aparece depois do keepalive (~15–30 s).

## VS Code no Pi (Remote‑SSH)

1. Instale a extensão **Remote ‑ SSH**.
2. Acrescente ao `~/.ssh/config`:
   ```
   Host rpi-fog
     HostName localhost
     Port 2222
     User pi
     IdentityFile ~/Documents/projeto_final/rpi/.ssh/id_rpi
     UserKnownHostsFile ~/Documents/projeto_final/rpi/.ssh/known_hosts
   ```
3. `F1 → Remote‑SSH: Connect to Host… → rpi-fog → Open Folder /opt/fog`.

A primeira conexão é lenta por causa da emulação. Para manter uma única fonte
do código, edite em `rpi/fog/` no notebook e rode `deploy_fog.sh`. Edite
direto no Pi só para experimentos.

## Limitações (para o artigo)

- **RAM:** a VM tem 4 GB, como um Pi 4, então os números de memória são representativos.
- **CPU:** a emulação TCG é **mais lenta** que um Cortex‑A72 real. Os tempos do L2 são um **limite superior pessimista**.
- **Relógio:** as latências comparam o relógio do Pi com o do notebook. Com internet, o Pi sincroniza por NTP. Offline, confira `timedatectl` antes de uma rodada medida.
