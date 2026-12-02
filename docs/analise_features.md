# Análise de features e do detector (L1)

Base: `runs/mafaulda_replay_20261122_130047` (M1 só normal; M2 normal → desbalanceamento 10/25 g → normal → desalinhamento horizontal 1,0 mm / vertical 1,27 mm → normal). Para conferir, também foram usadas as rodadas `demo_20261121_152816` e `demo_20261120_182805`.
Ferramenta: `tools/detector_replay.py`. Ela reimplementa o `detector.cpp` sobre os `node_<m>.csv` e reproduz 100 % dos estados do firmware no MaFaulDa (≈99 % nas rodadas demo).

## 1. Quais features detectam cada falha

Tabela 1. Separação média em relação ao normal, em desvios-padrão da linha de base normal (M1 + M2 antes de 300 s). Sinal: + aumenta, − diminui.

| feature | desbal. 10 g | desbal. 25 g | desal. horiz. 1 mm | desal. vert. 1,27 mm |
|---|---:|---:|---:|---:|
| vel_rms_y | **+15,0** | **+36,1** | −0,1 | −0,4 |
| v1x_y | +12,3 | +29,2 | −0,1 | −0,3 |
| vel_rms_x | +12,8 | +24,7 | −0,1 | −0,6 |
| v1x_x | +12,4 | +23,9 | −0,1 | −0,6 |
| ecc_sb_db (corrente) | +13,8 | +33,6 | 0,0 | +0,5 |
| acc_rms_x | +9,2 | +21,6 | +2,4 | +3,1 |
| kurt_x | −8,9 | −7,9 | **+6,6** | **+8,0** |
| kurt_z | −0,7 | −1,6 | +1,8 | +6,6 |
| crest_x | −4,6 | −4,2 | +2,9 | +2,5 |
| v2x_* | ≤ +6,4 | | ≤ 0,6 | ≤ 1,1 |
| áudio (bandas) | ≤ 1,8 | | ≤ 2,9 | ≤ 3,3 |

- **Desbalanceamento:** clássico, com 1X e velocidade RMS nos eixos radiais. A feature que dispara (`z_feat`) foi `vel_rms_y` em 51 das 60 janelas e `vel_rms_x` nas demais. No 25 g, a velocidade chega a ~10 mm/s, na zona ISO D, o que força o alarme mesmo sem z-score.
- **Desalinhamento:** no MaFaulDa, ele **não** aparece em 1X/2X nem na velocidade. O detector dispara só pela **curtose em x** (`kurt_x`, 60/60 janelas), com reforço de `crest_x`, `acc_rms_x` e, no vertical, `kurt_z`. Ou seja, a assinatura é impulsiva e de alta frequência, não a do 2X de livro-texto. Consequência prática: a zona **ISO 20816 não acusaria essa falha**, já que a velocidade fica inalterada. O alarme depende do z-score multivariável.
- **Ressalva para o artigo:** `ecc_sb_db` responde ao desbalanceamento porque a corrente do replay é **sintética**: `sources.py` injeta a severidade de desbalanceamento no modelo. Não é evidência do dataset e não pode ser apresentada como tal. Sem essa feature, a detecção não muda, porque a feature dominante é `vel_rms_y`.
- Na Tabela 1, a curtose **cai** no desbalanceamento: o sinal fica dominado por uma senoide de 1X, cuja curtose tende a 1,5.

## 2. Os 9 FP de M2: cauda da EMA, não dado anormal

Todos os 9 FP estão logo **depois** do fim de cada falha: 6 janelas (601–627 s) e 3 janelas (1001–1012 s). As features cruas voltam ao normal na primeira janela após a troca. Por exemplo, `vel_rms_y` cai de 1,71 para 0,46 mm/s. O z-score, porém, é calculado sobre a **EMA** (α = 0,3) e decai de forma geométrica, com razão 0,7 por janela: 24,8 → 17,4 → 12,3 → 8,5 → 6,1 → 4,3 → 2,6. O alarme só é liberado quando o z cai abaixo de 3.

O mesmo mecanismo explica a **diferença de atraso** entre as falhas (10 s × 15 s). Na primeira janela, z ≈ α·Δ:
- desbalanceamento, 0,3 × 15 σ ≈ 4,5 (o registrado foi 4,8): já acima do limite;
- desalinhamento, 0,3 × 6,6 σ ≈ 2,0 (o registrado foi 1,99): abaixo do limite, o que custa uma janela a mais.

Os 5 FN são as janelas de SUSPEITO, necessárias para a persistência n = 3, e são o custo esperado do filtro.

![z_max e alarmes](fig_detector_cauda.png)

**Leitura operacional.** No mundo real, a falha não "some" sozinha: ela termina com um reparo. A cauda de 15–30 s após a remoção é benigna, e o relatório já registra **0 eventos de falso alarme**. Os 9 FP são um artefato da rotulagem por janela num cenário de remoção instantânea. Ainda assim, vale reduzi-los.

## 3. Variantes testadas offline

Tabela 2. Variantes do detector nas três rodadas. Avaliação por nó: excluí aprendizado, motor parado e vibração externa (causa comum, tratada no fog).

| variante | MaFaulDa M2 | MaFaulDa M1 FP | demo M2 | demo M1 FP | atraso desal. |
|---|---|---:|---|---:|---:|
| atual: α = 0,3 | F1 0,943 (9 FP / 5 FN) | 0 | 0,965 (5 FP / 5 FN) | 5 | 15 s |
| α = 0,5 | 0,967 (4 / 4) | 0 | 0,972–0,975 | 2 | 10 s |
| α = 1,0 (sem EMA) | 0,914 (0 / 19) | **4** | 0,979 | 2 | 10 s |
| α = 0,3 + liberação | 0,970 (2 / 5) | 0 | 0,979 | 1 | 15 s |
| **α = 0,5 + liberação** | **0,975 (2 / 4)** | **0** | **0,979–0,982** | **1** | **10 s** |

**Liberação:** em ALARME, se 2 janelas **cruas** seguidas ficarem abaixo do limite, a EMA é reiniciada no valor atual.

Sem EMA (α = 1), M1 passa a ter FP, porque o z cru do normal encosta em 3 (curva cinza da figura). Por isso a EMA existe. A combinação proposta mantém a suavização na **entrada** do alarme e usa o dado cru só para a **saída**.

**Cuidado com o ajuste.** Os parâmetros foram escolhidos sobre as mesmas três rodadas. A validação exige uma rodada nova, depois de portar a mudança para `detector.cpp` / `sim/detector.py` / `node_config.h` e passar o `test_core`.

## 4. Assimetria de latência M2 × M1

Tabela 3. Latências por etapa, em ms: mediana / p95.

| etapa | M1 (DevKit V1) | M2 (S3) |
|---|---|---|
| t_feat (extração) | 315 / 316 | 301 / 301 |
| aquisição → publicação (no nó) | 245 | 235 |
| **publicação → fog (Wi-Fi + MQTT)** | **32 / 54** | **143 / 333** |
| fog → nuvem | 39 / 76 | 131 / 363 |

A diferença **não** está no processamento: a S3 é até 14 ms mais rápida. Está toda no trecho publicação → fog, mesmo com RSSI melhor em M2 (−37 contra −48 dBm).

Hipóteses, ainda não verificadas:
- **Economia de energia do Wi-Fi.** `net.cpp` chama `esp_wifi_set_ps(WIFI_PS_MIN_MODEM)`, que retém pacotes até o beacon DTIM (~100 ms). O comportamento pode diferir entre o ESP32 e o S3.
- **Diferença de relógio SNTP.** `lat_pub_to_fog` compara relógios do nó e do fog.

O fog→nuvem maior em M2 é estranho, porque esse trecho não passa pelo nó. Uma explicação possível é a ordem de processamento no fog emulado: M2 chega depois de M1 e espera na fila. Isso precisa ser checado.

**Teste A/B proposto:** uma rodada curta com `WIFI_PS_NONE` nas duas placas. Se o p95 de M2 cair para ~50 ms, a causa é a economia de energia.

Obs.: a diferença aquisição→publicação (~240 ms) é menor que `t_feat` (~310 ms). Vale conferir em que ponto do código `t_acq_end_ms` é carimbado.
