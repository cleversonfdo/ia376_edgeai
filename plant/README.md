# L0 — `plant`: emulated sensors and machines, in their own container

L0 is the only non-physical link on the plant side. It runs in isolation: a
container **with no network** (it talks to the boards only over serial/USB), with
its own runtime and logs. It generates, in real time, what the ADXL345 (triaxial
vibration, 3200 Hz), the SCT-013 (current, 5 kHz) and the INMP441 (audio, 16 kHz)
would deliver:

| Source | File | Contents |
|---|---|---|
| synthetic | `sim/signal_model.py` | physical model of the faults (unbalance, misalignment, looseness, external vibration, load) |
| MaFaulDa | `sim/sources.py` | real test-rig vibration and audio (50 kHz → 3.2 / 16 kHz, `resample_poly`); synthetic current consistent with the tachometer |

## Usage

```bash
cd ~/Documents/projeto_final
bash plant/run.sh demo               # synthetic scenario (sim/scenarios/demo.json)
bash plant/run.sh mafaulda_replay    # real data; passes --mafaulda dataset automatically
```
- The first time, the image is built (~1–2 min).
- Ctrl+C stops it. The run is saved in `runs/<scenario>_<date>/` (ground truth in `truth.csv`), and the evaluation is the same as before.
- Ports are set in `plant/ports.env`. The script refuses to run if something else is using the ports (monitor, probe).
- The code in `sim/` is mounted read-only: after editing the simulator, just run again, no rebuild needed.

## MaFaulDa

**Vibration scale.** With the nominal accelerometer sensitivity (0.1 V/g), the
MaFaulDa normal class between 25 and 35 Hz gives 40–72 mm/s of radial velocity
(zone D) and saturates the emulated ADXL345 (±4 g). The simulator uses an
**effective** scale of 4.6 V/g (`MFD_VIB_SCALE_V_PER_G` in `sim/sources.py`),
which brings the normal radial median to ~1.2 mm/s (zone A). It is a single
factor for all classes: with it, the 25 g unbalance sits at ~8.5 mm/s (zone D)
and the fault-to-normal ratios used by the detector do not change.

```bash
source .venv/bin/activate
python -m tools.extract_mafaulda      # dataset/*.tgz -> dataset/<class>/...
```
On the first window of each class, the feeder measures the rotation of each file
from the tachometer and stores it in `dataset/index.json`, so the first windows
take longer.

## Why the whole `/dev` is mounted

The ESP32-S3 native USB may disappear and come back when the board resets,
sometimes as a different `/dev/ttyACM*`. With `/dev` mounted and the cgroup rule
restricted to serial ports (`c 166:*`, `c 188:*`), the `by-id` links remain valid
and the feeder reopens the port by itself.
