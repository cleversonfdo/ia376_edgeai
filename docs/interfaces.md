# Interfaces do sistema

## 1. Barramento de sensor emulado (PC ↔ ESP32, USB-serial)

Especificação completa em `sim/protocol.py`. Resumo:

| Item | Valor |
|---|---|
| Quadro | `A5 5A` · tipo (u8) · tamanho (u16) · payload · CRC-16/CCITT-FALSE (u16) |
| Velocidade | 2 000 000 baud (ESP32 DevKit V1 via CH9102X; S3 via USB nativa) |
| Fluxo | o nó envia `REQ` (pede 2 s); o PC responde `WIN_START`, blocos `VIB`/`CUR`/`AUD` a cada 20 ms em tempo real e `WIN_END` |
| Taxa útil | 61,2 kB/s (vibração 19,2 + corrente 10 + áudio 32) ≈ 0,49 Mbit/s |
| Bloco de 20 ms | 64 amostras × 3 eixos (vibração), 100 (corrente), 320 (áudio) |

O `win_id` é só o número de série da janela; o rótulo fica no PC (`truth.csv`).

| Grandeza | Taxa | Formato | Equivale a |
|---|---|---|---|
| Vibração x, y, z | 3200 Hz | int16, 3,9 mg/LSB, ±4 g | ADXL345 (SPI) |
| Corrente | 5000 Hz | contagens do ADC de 12 bits, polarização em 1,65 V | SCT-013-005 + divisor |
| Áudio | 16 000 Hz | PCM int16 | INMP441 (I2S) |

Eixos: x = radial horizontal, y = radial vertical (sente 1 g), z = axial.

## 2. Tópicos MQTT (broker no fog, porta 1883)

| Tópico | Sentido | QoS | Retido | Conteúdo |
|---|---|---|---|---|
| `ia376/{m}/features` | L1 → L2 | 0 | não | binário, 168 B (layout em `common/payload.py`) |
| `ia376/{m}/alert` | L1 → L2 | 1 | não | JSON: `win_id`, `z`, `feat`, `zone`, `t` |
| `ia376/{m}/status` | L1 → L2 | 1 | sim | JSON: `online`, `fw`, `heap`, `heap_min`, `rssi`, `uptime_s`; LWT `{"online": false}` |
| `ia376/{m}/config` | L2 → L1 | 1 | sim | JSON: `z_limit`, `persist_n`, `ema_alpha`, `cycle_s` |
| `ia376/fleet/event` | L2 → L3 | 1 | não | JSON: veredito da frota quando muda |
| `ia376/{m}/fogdata` | L2 → L3 | 1 | não | JSON do fog: features decodificadas, veredito, `rx_fog_ms`, latências |
| `ia376/fog/bridge_state` | L2 → L3 | — | sim | `1`/`0`: ponte do fog conectada/caída (notificação do Mosquitto) |
| `ia376/{m}/ota` | L3 → L1 | 1 | sim | (Nível 3) URL + SHA-256 do firmware novo |

`{m}` ∈ {`m1`, `m2`}. Features em QoS 0: perder uma não importa, a próxima chega no ciclo seguinte.

**Dois brokers.** O do fog (`rpi-fog`, porta 1883, repassada pelo notebook) atende os nós.
O da nuvem (Docker, porta 1884) só recebe a **ponte** do fog, que encaminha (`out`, QoS 1,
com fila em disco) `fogdata`, `fleet/event`, `status` e `alert`. O ingestor da nuvem grava no
InfluxDB usando como horário a chegada ao fog; `lat_fog_to_cloud_ms` mede o atraso do enlace L2→L3, fila incluída.

## 3. Estados do nó

| Código | Estado | Significado |
|---|---|---|
| 0 | parado | corrente abaixo de 0,3 A: motor desligado, nada a comparar; o ciclo fica mais longo |
| 1 | aprendendo | primeiros 20 ciclos com motor ligado: estima média e desvio da máquina saudável |
| 2 | normal | z máximo abaixo do limiar |
| 3 | suspeito | z acima do limiar há menos de `persist_n` ciclos |
| 4 | alarme | z acima do limiar por `persist_n` ciclos seguidos, ou zona D da ISO 20816 |

## 4. Veredito da frota (fog)

| Veredito | Regra |
|---|---|
| ok | a máquina não está desviando |
| falha confirmada | a máquina está em alarme e a vizinha ativa está normal |
| causa comum | as duas desviam dentro da mesma janela de 15 s (carga, rede, base) |
| suspeita isolada | desvio sem vizinho ativo para comparar, ou só suspeito |

Limitação conhecida: se a vizinha tiver um falso alarme isolado durante uma falha real, a falha é classificada como causa comum naquele instante.
