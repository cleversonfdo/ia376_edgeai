# L1 node firmware (ESP-IDF ≥ 5.1; tested with 6.0.2)

A single project (`edge_node/`) for both boards:

| Board | Target | Machine | Sensor bus | Logs |
|---|---|---|---|---|
| ESP32 DevKit V1 (CH9102X) | `esp32` | m1 | UART0 at 2 Mbaud (same cable) | warnings only, on the same UART |
| ESP32-S3 N16R8 | `esp32s3` | m2 | native USB (**USB** connector) | **COM** connector, 115200 |

## Layout

```
edge_node/main/
  core/            portable C++ (no IDF), tested on the PC against Python
    rfft.*         real FFT (Hann, N/2 complex + split), 48 kB for N=8192
    features.*     31 features (port of sim/features.py); streaming audio
    detector.*     baseline + EMA + z + persistence + ISO 20816
    payload.hpp    168-byte binary message (= common/payload.py)
  sensor_link.*    emulated sensor-bus protocol (= sim/protocol.py)
  net.*            Wi-Fi, MQTT, LWT, retained config
  ml_model.*       TFLite Micro int8 (optional, CONFIG_EDGE_USE_MODEL)
  main.cpp         main loop
edge_node/test/    equivalence tests on the PC
```

## Tests on the PC (no board)

From the project root:

```bash
# features + detector: C++ vs Python on 43 windows (healthy, load, faults, stopped)
python firmware/edge_node/test/make_vectors.py /tmp/vec
g++ -O2 -std=c++17 -Ifirmware/edge_node/main/core firmware/edge_node/test/test_core.cpp \
    firmware/edge_node/main/core/*.cpp -o /tmp/vec/test_core
/tmp/vec/test_core /tmp/vec/vectors.bin /tmp/vec/out.csv
python firmware/edge_node/test/compare.py /tmp/vec/ref.csv /tmp/vec/out.csv

# bus parser: feeder stream with garbage between windows
python firmware/edge_node/test/make_stream.py /tmp/vec
g++ -O2 -std=c++17 -Ifirmware/edge_node/main -Ifirmware/edge_node/main/core \
    firmware/edge_node/test/test_link.cpp firmware/edge_node/main/sensor_link.cpp \
    firmware/edge_node/main/core/*.cpp -o /tmp/vec/test_link
/tmp/vec/test_link /tmp/vec/stream.bin /tmp/vec/link_out.csv
```

Expected result: maximum relative error ~1e-6 on the features; states and zones 100% identical.

## Build and flash

```bash
cd firmware/edge_node
# M1 — DevKit V1
idf.py set-target esp32
idf.py menuconfig        # "Nó de borda IA376": SSID, password, broker IP
idf.py build flash -p /dev/serial/by-id/<CH9102X>
# M2 — S3 (separate build folder, so set-target is not redone)
idf.py -B build_s3 -D SDKCONFIG=sdkconfig.s3 set-target esp32s3
idf.py -B build_s3 -D SDKCONFIG=sdkconfig.s3 menuconfig
idf.py -B build_s3 -D SDKCONFIG=sdkconfig.s3 build flash -p /dev/serial/by-id/<S3 COM port>
```

`set-target` applies `sdkconfig.defaults` + `sdkconfig.defaults.<target>`
(machine, bus, flash, PSRAM). The resulting `sdkconfig` files hold your Wi-Fi
credentials and are not versioned. After flashing, **close the monitor**: the
data port must be free for the feeder.

```bash
python -m sim.feeder --scenario sim/scenarios/demo.json \
  --ep m1=serial:/dev/serial/by-id/<CH9102X>:2000000 \
  --ep m2=serial:/dev/serial/by-id/<S3 USB_JTAG>:2000000
```

On the S3, logs go out through the COM connector (`idf.py -B build_s3 -D SDKCONFIG=sdkconfig.s3 monitor`)
while the feeder uses the USB connector.

## Measurements the firmware publishes

| Where | Field | What it measures |
|---|---|---|
| features | `t_feat_us` | extraction + detector + streaming audio Welch |
| features | `t_infer_us` | int8 inference |
| features | `t_acq_end_ms`, `t_pub_ms` | timestamps on the PC clock (sent in WIN_START; no SNTP needed) → latency to the fog |
| status | `heap`, `heap_min` | current and minimum free memory |
| status | `cpu_load` | (t_feat + t_infer) / cycle period |
| status | `crc_err`, `win_fail` | sensor-bus health |

## Memory (estimate)

Window: vibration 38.4 kB + current 16 kB (only the 8192 FFT samples; the
mean and RMS of the 10,000 samples are accumulated on reception). Audio is not
stored: Welch runs in streaming mode, every 512 samples. DSP: ~66 kB. Total
~120 kB, allocated in internal RAM on both boards (fair comparison).

## Hardware status

The core (`core/`) and the parser were first validated on the PC. The IDF layer
(`main.cpp`, `net.cpp`, `sensor_link.cpp` with UART/USB, `ml_model.cpp`) was then
built with ESP-IDF 6.0.2 and run on both boards; results are in
`docs/resultados_hw.md`. Other IDF versions may need small API adjustments.
