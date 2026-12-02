# IA376 — Manutenção preditiva na borda: a borda filtra, o fog compara

Projeto final de IA376O (FEEC/Unicamp, 2026S2). Continuação da proposta do
seminário intermediário: dois motores (M1 saudável, M2 com falhas), um nó
ESP32 por motor (L1), um nó fog com broker e regra de frota (L2, um
"Raspberry Pi 4" emulado como máquina virtual arm64) e uma "nuvem" com banco
de séries temporais, painel, treino e distribuição de modelos (L3).

Sem sensores físicos, os sinais vêm de um **barramento de sensor emulado**:
o PC entrega pela USB-serial, em tempo real, as amostras que o ADXL345, o
SCT-013 e o INMP441 entregariam. O Wi-Fi do nó carrega apenas features
(168 B por ciclo) e alertas, como na arquitetura proposta.

```
 L0 PC: sim/feeder.py ──USB-serial──► ESP32 DevKit V1 (M1) ─┐ L1
      (sintético ou MaFaulDa) ──────► ESP32-S3 N16R8 (M2) ─┤ Wi-Fi / MQTT :1883
                                                            ▼
 L2 rpi-fog (VM QEMU arm64, Debian 12): Mosquitto · fog-service (regra de frota)
                                                            │ ponte MQTT (fila) :1884
                                                            ▼
 L3 Docker: broker da nuvem · ingestor · InfluxDB · Grafana · registro de modelos · treino
```

## Estrutura

| Pasta | Conteúdo |
|---|---|
| `sim/` | gerador sintético, replay do MaFaulDa, protocolo serial, feeder, nó virtual (SIL), features e detector de referência, avaliação |
| `common/` | formato binário da mensagem de features (compartilhado com o fog e espelhado no firmware) |
| `ml/` | TinyML (L3): dataset com o mesmo extrator do nó, MLP de referência, treino Keras → int8 → `model_data.h` |
| `tools/` | rodar tudo sem placas (`run_sil`), exportar do InfluxDB, figura da linha do tempo, extrair o MaFaulDa |
| `artigo/` | artigo IEEE (LaTeX) |
| `plant/` | L0: contêiner do emulador de sensores (feeder), sem rede, ligado às placas pela USB — ver `plant/README.md` |
| `rpi/` | L2: VM `rpi-fog` (QEMU arm64 + cloud-init), `fog-service`, ponte MQTT para a nuvem, controle do enlace (`wan`) — ver `rpi/README.md` |
| `infra/` | L3: Docker Compose da nuvem (broker, ingestor, InfluxDB, Grafana, registro, treino) e configuração dos nós |
| `firmware/` | ESP-IDF, nó L1: núcleo C++ testado contra o Python, barramento de sensor, MQTT, TFLite Micro (ver firmware/README.md) |
| `docs/` | interfaces (serial, MQTT, estados) e figuras |

**Notebook novo?** Siga `SETUP.md`. Roteiro de testes completo: `docs/testes.md`.

## Como rodar (sem hardware)

```bash
# 1. ambiente Python
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

# 2. nuvem (L3) e fog (L2)
cd infra && docker compose up -d --build --remove-orphans && cd ..
bash rpi/start_rpi.sh            # outro terminal; detalhes em rpi/README.md
# Grafana: http://localhost:3000 (admin / ia376) -> pasta IA376

# 3. emulador de sensores (um endpoint por máquina)
python -m sim.feeder --scenario sim/scenarios/demo.json --ep m1=tcp:5001 --ep m2=tcp:5002

# 4. nós virtuais (outros dois terminais)
python -m sim.virtual_node --machine m1 --feeder localhost:5001 --mqtt localhost --log runs/m1.csv
python -m sim.virtual_node --machine m2 --feeder localhost:5002 --mqtt localhost --log runs/m2.csv

# 5. avaliação
python -m sim.evaluate --run runs/demo_<data> --node m1=runs/m1.csv --node m2=runs/m2.csv
```

Para testes rápidos: `--no-pace --time-scale 10` no feeder e `--cycle 0.5` nos nós.

## Com os ESP32

Portas em `plant/ports.env` (`ls /dev/serial/by-id/`). O L0 roda no contêiner `plant`:
```bash
bash plant/run.sh demo                # sintético
bash plant/run.sh mafaulda_replay     # MaFaulDa
```

## Dados reais (MaFaulDa)

Baixe em `dataset/` os pacotes `normal`, `imbalance`, `horizontal-misalignment` e
`vertical-misalignment` (.tgz) e extraia com `python -m tools.extract_mafaulda`. Depois:

```bash
python -m sim.feeder --scenario sim/scenarios/mafaulda_replay.json --mafaulda dataset ...
```

Vibração e áudio são reais (reamostrados para 3200 Hz e 16 kHz e
quantizados como o ADXL345/INMP441). A corrente é sintética, coerente com a
rotação medida pelo tacômetro. Confira a ordem das colunas e a sensibilidade
dos acelerômetros no README do dataset (`sim/sources.py`, `acc_v_per_g`).

## Parâmetros

Todos em `sim/config.py` (espelhados no firmware). Destaques: janela de 2 s;
FFT de 2048 pontos na vibração (Δf = 1,56 Hz), 8192 na corrente
(Δf = 0,61 Hz), 1024 no áudio; z-score com EMA (α = 0,3), limiar 3 e
persistência de 3 ciclos; zonas ISO 20816 (1,4 / 2,8 / 4,5 mm/s).
