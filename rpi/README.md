# L2 — `rpi-fog`: the "Raspberry Pi" as an arm64 virtual machine

The fog node is a device of its own: a QEMU **arm64** VM (Cortex-A72 CPU,
4 vCPU and 4 GB by default, like a Pi 4) running **Debian 12**, the same base as
Raspberry Pi OS. It has a hostname, a `pi` user, SSH, a web console (Cockpit) and
systemd services. The final runs used 2 vCPU and 1 GB with low priority to reduce
the load on the notebook (`RPI_CPUS`, `RPI_MEM`, `RPI_NICE` in `start_rpi.sh`).

```
ESP32 (L1) ──Wi-Fi──▶ notebook:1883 ──▶ rpi-fog (L2)
                                          mosquitto ◀──▶ fog-service (fleet rule)
                                          │ MQTT bridge, QoS 1, disk queue
                                          ▼ 10.0.2.2:1884
                        notebook, Docker (L3): cloud-broker → cloud-ingest → InfluxDB → Grafana
```

| On rpi-fog | Role |
|---|---|
| `mosquitto` | broker for the nodes (port 1883) and **bridge to the cloud** (`/etc/mosquitto/conf.d/bridge.conf`) |
| `fog-service` (systemd) | decodes the features, applies the fleet rule, publishes the node configuration and delivers `ia376/<m>/fogdata` to the local broker, **without waiting for the cloud** |
| `wan` | simulates the cloud link: `wan status \| up \| down \| degrade <ms> [loss_%]` |
| Cockpit (`:9090`) | Pi dashboard: CPU, RAM, services, logs, terminal |

The fog does not know the cloud database. If the link goes down, the bridge
queues the messages and delivers them when it comes back. Each point carries the
time it arrived at the fog, so the Grafana timeline stays complete.

The ESP32 boards **do not need to be reflashed**: they keep using the notebook IP,
whose port 1883 is forwarded to the VM.

## 1–2. Prerequisites (once)

```bash
sudo apt install -y qemu-system-arm qemu-efi-aarch64 qemu-utils cloud-image-utils tmux
mkdir -p ~/Documents/projeto_final/rpi/images && cd ~/Documents/projeto_final/rpi/images
wget https://cloud.debian.org/images/cloud/bookworm/latest/debian-12-genericcloud-arm64.qcow2
```

## 3. Start

```bash
cd ~/Documents/projeto_final/infra && docker compose up -d --build --remove-orphans && cd ..   # cloud (L3)
tmux new -s rpi bash rpi/start_rpi.sh                                                        # fog (L2)
```

- Pi console: login `pi` / `ia376` (local lab VM only). To leave tmux without shutting down the Pi: **Ctrl-B**, then **D**. To come back: `tmux attach -t rpi`.
- To shut down: `sudo poweroff` in the console. Avoid Ctrl-A X, which powers off without closing files.
- The **first boot** installs packages under emulation and takes hours. If the console stops at `Press Enter to continue.`, press Enter. Then run `bash rpi/tune_boot.sh` once: subsequent boots take ~6 min.

## 4. Deploy or update L2 (another terminal)

```bash
bash rpi/deploy_fog.sh
```
Copies `rpi/fog/`, `common/payload.py`, the node configuration, the bridge and
`wan`, and restarts `mosquitto` and `fog-service`. Run it again whenever you
change something in `rpi/` or in `infra/config/node_config.json`.

## 5. Check

```bash
ssh -i rpi/.ssh/id_rpi -p 2222 pi@localhost          # log in to the Pi
  systemctl is-active mosquitto fog-service
  wan status                                          # bridge to the cloud: 1 = connected
  sudo journalctl -fu fog-service                     # fleet decisions
  mosquitto_sub -t 'ia376/+/status' -v                # nodes connected to the Pi
```
- **Cockpit:** https://localhost:9090 (`pi` / `ia376`). The certificate is self-signed; accept the browser warning.
- **Grafana (L3):** http://localhost:3000. The "Latência" (latency) panel shows acquisition→fog and fog→cloud; "Enlace fog → nuvem" (fog → cloud link) shows the bridge state.

The SSH key `rpi/.ssh/id_rpi` is generated locally by `start_rpi.sh` and is not versioned.

## 6. L2 → L3 link resilience test

On the Pi, during a run:
```bash
wan down            # cloud unreachable (port 1884 only; ESP32 and SSH keep working)
wan degrade 300 5   # or: poor link, +300 ms and 5% loss
wan up              # back to normal
```
Expected: the fog keeps deciding; Grafana stops receiving during the outage, and
the link panel turns red. When the link returns, the gap is filled with the same
timestamps, and `lat_fog_to_cloud_ms` shows how long each point waited in the queue.
The bridge state appears after the keepalive (~15–30 s).

## VS Code on the Pi (Remote-SSH)

1. Install the **Remote - SSH** extension.
2. Add to `~/.ssh/config`:
   ```
   Host rpi-fog
     HostName localhost
     Port 2222
     User pi
     IdentityFile ~/Documents/projeto_final/rpi/.ssh/id_rpi
     UserKnownHostsFile ~/Documents/projeto_final/rpi/.ssh/known_hosts
   ```
3. `F1 → Remote-SSH: Connect to Host… → rpi-fog → Open Folder /opt/fog`.

The first connection is slow because of the emulation. To keep a single source of
the code, edit in `rpi/fog/` on the notebook and run `deploy_fog.sh`. Edit directly
on the Pi only for experiments.

## Limitations (for the paper)

- **RAM:** the VM memory matches a Raspberry Pi, so the memory figures are representative.
- **CPU:** TCG emulation is **slower** than a real Cortex-A72. L2 timings are a **pessimistic upper bound**.
- **Clock:** the latencies compare the Pi clock with the notebook clock. With internet access, the Pi syncs via NTP. Offline, check `timedatectl` before a measured run (`rpi/pi_clock.py` keeps the Pi clock aligned with the notebook).
