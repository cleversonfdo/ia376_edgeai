# IA376 — Predictive maintenance at the edge: the edge filters, the fog compares

Final project for IA376O (FEEC/Unicamp, 2nd semester 2026). It continues the
proposal from the mid-term seminar: two motors (M1 healthy, M2 with faults), one
ESP32 node per motor (L1), a fog node with a broker and a fleet rule (L2, a
"Raspberry Pi 4" emulated as an arm64 virtual machine), and a "cloud" with a
time-series database, dashboard, training and model distribution (L3).

With no physical sensors, the signals come from an **emulated sensor bus**: the
PC streams over USB-serial, in real time, the samples that the ADXL345, the
SCT-013 and the INMP441 would deliver. The node's Wi-Fi carries only features
(168 B per cycle) and alerts, as in the proposed architecture.

```
 L0 PC: sim/feeder.py ──USB-serial──► ESP32 DevKit V1 (M1) ─┐ L1
      (synthetic or MaFaulDa) ──────► ESP32-S3 N16R8 (M2) ─┤ Wi-Fi / MQTT :1883
                                                            ▼
 L2 rpi-fog (QEMU arm64 VM, Debian 12): Mosquitto · fog-service (fleet rule)
                                                            │ MQTT bridge (queue) :1884
                                                            ▼
 L3 Docker: cloud broker · ingestion · InfluxDB · Grafana · model registry · training
```

## Repository layout

| Folder | Contents |
|---|---|
| `sim/` | synthetic signal generator, MaFaulDa replay, serial protocol, feeder, virtual node (SIL), reference features and detector, evaluation |
| `common/` | binary format of the feature message (shared with the fog and mirrored in the firmware) |
| `ml/` | TinyML (L3): dataset built with the same extractor as the node, reference MLP, Keras training → int8 → `model_data.h` |
| `tools/` | run everything without boards (`run_sil`), live fault injection (`falha`), InfluxDB export, plots, MaFaulDa extraction |
| `plant/` | L0: sensor-emulator container (feeder), with no network, connected to the boards over USB — see `plant/README.md` |
| `rpi/` | L2: `rpi-fog` VM (QEMU arm64 + cloud-init), `fog-service`, MQTT bridge to the cloud, link control (`wan`) — see `rpi/README.md` |
| `infra/` | L3: cloud Docker Compose (broker, ingestion, InfluxDB, Grafana, registry, training) and node configuration |
| `firmware/` | ESP-IDF L1 node: C++ core tested against the Python reference, sensor bus, MQTT, TFLite Micro — see `firmware/README.md` |
| `docs/` | interfaces (serial, MQTT, states), results and figures |
| `notebooks/` | live view of the L0 signals |

**New machine?** Follow `SETUP.md`. Full test checklist: `docs/testes.md`.
(Most documentation inside the folders is in Portuguese.)

## How to run (without hardware)

```bash
# 1. Python environment
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

# 2. cloud (L3) and fog (L2)
cd infra && docker compose up -d --build --remove-orphans && cd ..
bash rpi/start_rpi.sh            # another terminal; details in rpi/README.md
# Grafana: http://localhost:3000 (admin / ia376) -> folder IA376

# 3. sensor emulator (one endpoint per machine)
python -m sim.feeder --scenario sim/scenarios/demo.json --ep m1=tcp:5001 --ep m2=tcp:5002

# 4. virtual nodes (two more terminals)
python -m sim.virtual_node --machine m1 --feeder localhost:5001 --mqtt localhost --log runs/m1.csv
python -m sim.virtual_node --machine m2 --feeder localhost:5002 --mqtt localhost --log runs/m2.csv

# 5. evaluation
python -m sim.evaluate --run runs/demo_<date> --node m1=runs/m1.csv --node m2=runs/m2.csv
```

For quick tests: `--no-pace --time-scale 10` in the feeder and `--cycle 0.5` in the nodes.

## With the ESP32 boards

Serial ports go in `plant/ports.env` (`ls /dev/serial/by-id/`). L0 runs in the `plant` container:
```bash
bash plant/run.sh demo                # synthetic
bash plant/run.sh mafaulda_replay     # MaFaulDa
```

Wi-Fi SSID, password and broker address are set with `idf.py menuconfig`
("Nó de borda IA376"). They are stored in `sdkconfig`, which is not versioned.

## Real data (MaFaulDa)

Download the `normal`, `imbalance`, `horizontal-misalignment` and
`vertical-misalignment` packages (.tgz) into `dataset/` and extract them with
`python -m tools.extract_mafaulda`. Then:

```bash
python -m sim.feeder --scenario sim/scenarios/mafaulda_replay.json --mafaulda dataset ...
```

Vibration and audio are real (resampled to 3200 Hz and 16 kHz and quantized like
the ADXL345/INMP441), with a single effective accelerometer scale of 4.6 V/g
(`sim/sources.py`, `acc_v_per_g`). The current is synthetic, consistent with the
rotation measured by the tachometer.

## Parameters

All in `sim/config.py` (mirrored in the firmware). Highlights: 2-s window;
2048-point FFT for vibration (Δf = 1.56 Hz), 8192 for current
(Δf = 0.61 Hz), 1024 for audio; z-score with EMA (α = 0.5) and release after
2 normal windows, threshold 3 and persistence of 3 cycles; ISO 20816 zones
(1.4 / 2.8 / 4.5 mm/s).
