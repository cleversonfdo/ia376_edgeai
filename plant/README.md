# L0 — `plant`: sensores e máquinas emulados, em contêiner próprio

O L0 é o único elo não físico do lado da planta. Ele roda isolado: contêiner
**sem rede** (fala com as placas só pela serial/USB), com runtime e logs
próprios. Gera, em tempo real, o que o ADXL345 (vibração triaxial, 3200 Hz),
o SCT‑013 (corrente, 5 kHz) e o INMP441 (áudio, 16 kHz) entregariam:

| Fonte | Arquivo | Conteúdo |
|---|---|---|
| sintética | `sim/signal_model.py` | modelo físico das falhas (desbalanceamento, desalinhamento, folga, vibração externa, carga) |
| MaFaulDa | `sim/sources.py` | vibração e áudio reais de bancada (50 kHz → 3,2 / 16 kHz, `resample_poly`); corrente sintética coerente com o tacômetro |

## Uso

```bash
cd ~/Documents/projeto_final
bash plant/run.sh demo               # cenário sintético (sim/scenarios/demo.json)
bash plant/run.sh mafaulda_replay    # dados reais; passa --mafaulda dataset sozinho
```
- Na primeira vez, a imagem é construída (~1–2 min).
- Ctrl+C encerra. A rodada fica em `runs/<cenário>_<data>/` (gabarito `truth.csv`), e a avaliação é a mesma de antes.
- As portas ficam em `plant/ports.env`. O script recusa rodar se outra coisa estiver usando as portas (monitor, sonda).
- O código em `sim/` é montado somente leitura: editou o simulador, rode de novo, sem rebuild.

## MaFaulDa

**Escala da vibração.** Com o nominal dos acelerômetros (0,1 V/g), a classe
normal do MaFaulDa entre 25 e 35 Hz dá 40–72 mm/s de velocidade radial (zona D)
e satura o ADXL345 emulado (±4 g). O simulador usa uma escala **efetiva** de
4,6 V/g (`MFD_VIB_SCALE_V_PER_G` em `sim/sources.py`), que leva a mediana
normal radial a ~1,2 mm/s (zona A). É um único fator para todas as classes:
com ele, o desbalanceamento de 25 g fica em ~8,5 mm/s (zona D) e as razões
falha/normal que o detector usa não mudam.

```bash
source .venv/bin/activate
python -m tools.extract_mafaulda      # dataset/*.tgz -> dataset/<classe>/...
```
Na primeira janela de cada classe o feeder mede a rotação de cada arquivo pelo
tacômetro e guarda em `dataset/index.json`, por isso as primeiras janelas
demoram mais.

## Por que `/dev` inteiro está montado

A USB nativa do ESP32‑S3 pode sumir e voltar quando a placa reinicia, às vezes
com outro `/dev/ttyACM*`. Com `/dev` montado e a regra de cgroup restrita a
portas seriais (`c 166:*`, `c 188:*`), os links `by-id` continuam válidos e o
feeder reabre a porta sozinho.
