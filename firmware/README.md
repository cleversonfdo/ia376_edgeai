# Firmware do nó L1 (ESP-IDF ≥ 5.1)

Um único projeto (`edge_node/`) para as duas placas:

| Placa | Alvo | Máquina | Barramento de sensor | Logs |
|---|---|---|---|---|
| ESP32 DevKit V1 (CH9102X) | `esp32` | m1 | UART0 a 2 Mbaud (mesmo cabo) | só avisos, na mesma UART |
| ESP32-S3 N16R8 | `esp32s3` | m2 | USB nativa (conector **USB**) | conector **COM**, 115200 |

## Organização

```
edge_node/main/
  core/            C++ portável (sem IDF), testado no PC contra o Python
    rfft.*         FFT real (Hann, N/2 complexa + separação), 48 kB p/ N=8192
    features.*     31 features (porte de sim/features.py); áudio em fluxo
    detector.*     linha de base + EMA + z + persistência + ISO 20816
    payload.hpp    mensagem binária de 168 B (= common/payload.py)
  sensor_link.*    protocolo do barramento emulado (= sim/protocol.py)
  net.*            Wi-Fi, MQTT, LWT, config retida
  ml_model.*       TFLite Micro int8 (opcional, CONFIG_EDGE_USE_MODEL)
  main.cpp         ciclo principal
edge_node/test/    testes de equivalência no PC
```

## Testes no PC (sem placa)

Na raiz do projeto:

```bash
# features + detector: C++ x Python em 43 janelas (saudável, carga, falhas, parado)
python firmware/edge_node/test/make_vectors.py /tmp/vec
g++ -O2 -std=c++17 -Ifirmware/edge_node/main/core firmware/edge_node/test/test_core.cpp \
    firmware/edge_node/main/core/*.cpp -o /tmp/vec/test_core
/tmp/vec/test_core /tmp/vec/vectors.bin /tmp/vec/out.csv
python firmware/edge_node/test/compare.py /tmp/vec/ref.csv /tmp/vec/out.csv

# parser do barramento: fluxo do feeder com lixo entre janelas
python firmware/edge_node/test/make_stream.py /tmp/vec
g++ -O2 -std=c++17 -Ifirmware/edge_node/main -Ifirmware/edge_node/main/core \
    firmware/edge_node/test/test_link.cpp firmware/edge_node/main/sensor_link.cpp \
    firmware/edge_node/main/core/*.cpp -o /tmp/vec/test_link
/tmp/vec/test_link /tmp/vec/stream.bin /tmp/vec/link_out.csv
```

Resultado esperado: erro relativo máximo ~1e-6 nas features, estados e zonas 100% iguais.

## Compilar e gravar

```bash
cd firmware/edge_node
# M1 — DevKit V1
idf.py set-target esp32
idf.py menuconfig        # "Nó de borda IA376": SSID, senha, IP do broker
idf.py build flash -p /dev/serial/by-id/<CH9102X>
# M2 — S3 (outra pasta de build para não refazer o set-target)
idf.py -B build_s3 -D SDKCONFIG=sdkconfig.s3 set-target esp32s3
idf.py -B build_s3 -D SDKCONFIG=sdkconfig.s3 menuconfig
idf.py -B build_s3 -D SDKCONFIG=sdkconfig.s3 build flash -p /dev/serial/by-id/<porta COM do S3>
```

`set-target` aplica `sdkconfig.defaults` + `sdkconfig.defaults.<alvo>`
(máquina, barramento, flash, PSRAM). Depois de gravar, **feche o monitor**:
a porta de dados precisa ficar livre para o feeder.

```bash
python -m sim.feeder --scenario sim/scenarios/demo.json \
  --ep m1=serial:/dev/serial/by-id/<CH9102X>:2000000 \
  --ep m2=serial:/dev/serial/by-id/<USB_JTAG do S3>:2000000
```

No S3 os logs saem pelo conector COM (`idf.py -B build_s3 -D SDKCONFIG=sdkconfig.s3 monitor`)
enquanto o feeder usa o conector USB.

## Medições que o firmware já publica

| Onde | Campo | O que mede |
|---|---|---|
| features | `t_feat_us` | extração + detector + Welch do áudio em fluxo |
| features | `t_infer_us` | inferência int8 |
| features | `t_acq_end_ms`, `t_pub_ms` | carimbos no relógio do PC (vêm no WIN_START; dispensa SNTP) → latência até o fog |
| status | `heap`, `heap_min` | memória livre atual e mínima |
| status | `cpu_load` | (t_feat + t_infer) / período do ciclo |
| status | `crc_err`, `win_fail` | saúde do barramento de sensor |

## Memória (estimativa)

Janela: vibração 38,4 kB + corrente 16 kB (só as 8192 amostras da FFT; a
média e o RMS das 10 000 são acumulados no recebimento). O áudio não é
guardado: o Welch roda em fluxo, a cada 512 amostras. DSP: ~66 kB. Total
~120 kB, alocados na RAM interna nas duas placas (comparação justa).

## Ainda não verificado em hardware

O núcleo (`core/`) e o parser foram testados no PC. A camada IDF (`main.cpp`,
`net.cpp`, `sensor_link.cpp` com UART/USB, `ml_model.cpp`) foi checada só
quanto à sintaxe, contra cabeçalhos simulados. O primeiro build real pode
pedir pequenos ajustes de API conforme a versão do IDF instalada.
