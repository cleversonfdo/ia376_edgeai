# IA376 — Projeto final ESP32 + TinyML: estado e resultados (atualizado em 23/11/2026)

Registro para retomar o trabalho em outra sessão. Pasta do projeto: `~/Documents/projeto_final`.

## 1. Arquitetura atual (L0–L3)

| Camada | Implementação | Onde | Situação |
|---|---|---|---|
| **L0 sensores** | contêiner `plant` (sem rede; `/dev` montado) rodando `sim.feeder`: sintético (`sim/signal_model.py`) ou MaFaulDa (`sim/sources.py`, 50 kHz → 3,2 kHz vib / 16 kHz áudio; corrente sintética) | notebook (Docker, projeto `ia376-l0`) | validado em hardware com sintético e MaFaulDa (`bash plant/run.sh <cenário>`) |
| **L1 borda** | ESP32 DevKit V1 (M1, UART0 2 Mbaud via CH9102) e ESP32‑S3 N16R8 (M2, USB‑Serial‑JTAG); ESP‑IDF 6.0.2 | placas reais | validado em hardware |
| **L2 fog** | `rpi-fog`: VM QEMU arm64 (Cortex‑A72, Debian 12; **2 vCPU, 1 GB, nice 10** desde 23/11 — antes 4 vCPU, 4 GB) com Mosquitto + `fog-service` + ponte MQTT para a nuvem + `wan` | notebook (VM) | validado; **o fog em Docker foi descartado do projeto e do artigo** |
| **L3 nuvem** | Docker: `cloud-broker` (:1884), `cloud-ingest`, InfluxDB, Grafana (único dashboard), `cloud-registry`, `trainer` | notebook (Docker) | validado |

Fluxo: feeder → serial → ESP32 → Wi‑Fi MQTT `notebook:1883` (repassada pelo QEMU ao Pi) → `fog-service` (regra de frota) → `ia376/<m>/fogdata` QoS 1 → ponte Mosquitto (fila em disco) → `10.0.2.2:1884` → `cloud-ingest` → InfluxDB → Grafana. Os pontos levam o horário de chegada ao fog; `lat_fog_to_cloud_ms` mede o enlace L2→L3, fila incluída.

## 2. Resultados em hardware (cenário `demo`, 1700 s, duas placas)

### Detecção — idêntica em todas as rodadas

| Nível | Precisão | Revocação | F1 | FP |
|---|---|---|---|---|
| Nó M1 isolado | 0,000 | — | 0,000 | 27 janelas / 1 evento (vibração externa) |
| Nó M2 isolado | 0,834 | 0,958 | 0,892 | 27 janelas / 1 evento |
| **Sistema (falha confirmada no fog)** | **1,000** | **0,958** | **0,978** | **0** |

- Evento externo: 47 janelas reclassificadas como **causa comum** pelo fog (o L2 zera os falsos alarmes da borda).
- Atraso de detecção nos 3 episódios da M2 (desbalanceamento, desalinhamento, folga): **~10,0 s** = (persistência 3 − 1) × ciclo de 5 s.
- FN = 6: janelas de início antes da confirmação.
- Observação a verificar: 10 janelas normais classificadas como causa comum (provável cauda da EMA após o evento externo).

### Latências (L2 = rpi‑fog)

| Configuração | Aquisição → fog, mediana | p95 | Fog → nuvem, mediana | p95 |
|---|---|---|---|---|
| Etapa 1: fog grava direto no InfluxDB (síncrono) — rodada 21/11 13:20 | 368 / 369 ms | 1061 / 1175 ms | — | — |
| **Etapa 2: fog publica, ponte + fila — rodada 21/11 15:28 (`runs/demo_20261121_152816`)** | **275 / 265 ms** | **459 / 524 ms** | **34 ms** | **83 / 89 s** (fila da queda) |

- Teste de resiliência (rodada 15:28): `wan down` ~15:32:40 → `wan up` ~15:35:30 (~3 min). O fog decidiu sozinho; nenhuma janela perdida (contagens idênticas); o Grafana mostra o enlace vermelho e a **rampa** fog→nuvem de ~3 min → 0, assinatura de fila FIFO sem perdas (figura de resiliência do artigo).
- Cauda aquisição→fog caiu ~55% com a etapa 2, mas ainda há p95 ~0,5 s (Wi‑Fi e/ou emulação; não separado).

### Recursos (Tabela II)

| | M1 ESP32 | M2 ESP32‑S3 |
|---|---|---|
| Extração de features (mediana / p95) | 315,4 / 316,0 ms | 301,0 / 301,5 ms |
| Carga de CPU (mediana) | 6,3 % | 6,0 % |
| Heap mínimo livre | 41,8 kB | 104,5 kB |
| Payload | 168 B/msg; ~2,8 MB/dia (bruto contínuo: 5,29 GB/dia) | idem |
| Firmware (sem TinyML) | 0xDBE50 B (~880 kB), 51 % livre | 0xDA830 B (~875 kB), 51 % livre |
| RSSI | −40 a −43 dBm | −34 a −37 dBm |

- **Hipótese em aberto:** os ~300 ms de extração vêm de acumuladores em `double` no `core/features.cpp`, emulados em software (a FPU do ESP32/S3 é só precisão simples). Ainda não verificada.
- `t_infer` ainda nulo: o classificador int8 não está ativado.
- `rpi-fog`: `fog-service` ~3,6 MB de RAM, Mosquitto ~1,4 MB; boot ~6 min 16 s após `rpi/tune_boot.sh` (eram ~15 min). CPU do Pi emulado = limite superior pessimista; RAM representativa.

### Memória estática com TinyML (`idf.py size`, 23/11)

| | M1 ESP32 | M2 ESP32‑S3 |
|---|---|---|
| Imagem total | 967 790 B (~945 kB); ~47 % da partição de app livre | 968 273 B (~946 kB); ~47 % livre |
| Código em flash (.text) | 717 496 B | 719 280 B |
| Dados em flash (.rodata, inclui o modelo de 3784 B) | 140 432 B | 148 192 B |
| IRAM | 91 663 / 131 072 B (69,9 %) | 16 384 / 16 384 B (seção fixa de 16 kB) |
| DRAM / DIRAM | 53 847 / 180 736 B (29,8 %) | 118 381 / 341 760 B (34,6 %) |
| Heap mínimo em execução (2g) | 29,9 kB | 93,2 kB |

- O TinyML (runtime TFLite Micro + modelo) acrescentou ~87 kB à imagem da M1 e ~93 kB à da M2 em relação ao firmware sem modelo; o modelo em si tem 3784 B.
- Na S3 a "IRAM" listada é só a região fixa de 16 kB; o restante do código em RAM fica na DIRAM unificada, que tem 223 kB livres. Não é falta de memória.
- A margem que limita é o heap da M1 em execução (~30 kB livres, com Wi‑Fi, MQTT e a arena do modelo).

## 2b. Resultados com dados reais (MaFaulDa, cenário `mafaulda_replay`, 1100 s) — rodada 22/11 10:00 (`runs/mafaulda_replay_20261122_130047`)

Dataset completo em `dataset/` (normal 49, imbalance 333, horizontal 197, vertical 301 arquivos); o cenário usa arquivos com rotação de 25–35 Hz (9–11 por classe/nível). M1 só normal; M2: normal → desbalanceamento 10 g (300 s) → 25 g (450 s) → normal (600 s) → desalinhamento horizontal 1,0 mm (700 s) → vertical 1,27 mm (850 s) → normal (1000 s).

| Nível | Precisão | Revocação | F1 | FP |
|---|---|---|---|---|
| Nó M1 | — | — | — | **0** (488 janelas normais) |
| Nó M2 | 0,927 | 0,958 | 0,943 | 9 janelas, 0 eventos |
| **Sistema (fog)** | **0,927** | **0,958** | **0,943** | 9 |

- Atraso: desbalanceamento (10 g + 25 g, um episódio) **10,0 s**; desalinhamento (horizontal + vertical, um episódio) **15,0 s** (um ciclo a mais).
- Features que disparam (análise 22/11, `docs/analise_features.md`): desbalanceamento por `vel_rms_y`/`v1x_*` (+15 σ a 10 g, +36 σ a 25 g); **desalinhamento só pela curtose** (`kurt_x` +6,6/+8,0 σ, mais `crest_x`, `acc_rms_x`, `kurt_z` no vertical); velocidade e 1X/2X inalterados → a zona ISO 20816 sozinha não acusaria o desalinhamento. `ecc_sb_db` sobe com o desbalanceamento só porque a corrente do replay é sintética (severidade injetada): não citar como evidência do dataset.
- **Os 9 FP são cauda da EMA (α=0,3), confirmado:** as features cruas voltam ao normal na 1ª janela após a falha, mas z decai ×0,7 por janela (24,8→…→4,3→2,6): 6 janelas após o desbalanceamento, 3 após o desalinhamento. O mesmo efeito explica os atrasos: 1ª janela z ≈ α·Δ = 4,8 (desbal.) contra 1,99 (desal., abaixo de 3 → +1 ciclo = 15 s).
- Replay offline (`tools/detector_replay.py`, reproduz 100 % dos estados do firmware): **α=0,5 + liberação após 2 janelas cruas abaixo do limite** → M2 F1 0,943→**0,975** (FP 9→2), M1 0 FP mantido, atraso do desalinhamento 15→10 s; nas rodadas demo F1 do nó 0,965→0,979–0,982. Sem EMA (α=1) M1 passa a ter 4 FP. Ajustado sobre as mesmas rodadas: portar para `detector.cpp`/`sim/detector.py`/`node_config.h`, `test_core` e validar em rodada nova.
- Latências: M1 aquisição→fog 277 / 299 ms, fog→nuvem 39 / 76 ms; M2 **378 / 568 ms** e **131 / 363 ms**. Decomposição: extração igual (S3 até 14 ms mais rápida) e aquisição→publicação ~240 ms nas duas; **a diferença está toda em publicação→fog (Wi‑Fi+MQTT): 32/54 ms (M1) × 143/333 ms (M2)**, apesar do RSSI melhor da M2. Hipóteses: `WIFI_PS_MIN_MODEM` em `net.cpp` (retenção até o DTIM) com comportamento diferente no S3, ou offset SNTP. Teste A/B proposto: `WIFI_PS_NONE`. Fog→nuvem maior em M2 não passa pelo nó (ordem de processamento no fog? a checar). Conferir onde `t_acq_end_ms` é carimbado (acq→pub < t_feat).
- **Escala da vibração do MaFaulDa:** com o nominal dos acelerômetros (0,1 V/g; IMI 601A01/604B31) a classe normal dava 40–72 mm/s de velocidade radial (zona D) e saturava o ADXL345 emulado (±4 g; 35 % das amostras axiais). Adotada escala **efetiva única de 4,6 V/g** (`MFD_VIB_SCALE_V_PER_G` em `sim/sources.py`): normal radial 0,9–1,4 mm/s, axial 1,6–2,0 mm/s, desbalanceamento 25 g radial 8,5 mm/s, sem saturação. Fator único preserva as razões falha/normal. Limitação a declarar no artigo. A rodada anterior (09:28) com 0,1 V/g é inválida (zona D → alarme permanente nos dois nós → causa comum).

## 2c. Rodada MaFaulDa com firmware otimizado + detector novo — 22/11 15:13 (`runs/mafaulda_replay_20261122_181339`)

Primeira rodada de ponta a ponta com as quatro camadas separadas depois das mudanças de 22/11: extração otimizada (janela de Hann em tabelas fixas/`float`, momentos em inteiros) e detector com α = 0,5 + liberação após 2 janelas (`release_n`, também na config do fog).
- Extração: M1 **315 → 106 ms**, M2 **301 → 97 ms** (mediana); CPU ~2 %; heap mínimo M1 37,6 kB, M2 100,5 kB.
- Detecção M2: P 0,983, R 0,974, **F1 0,978, 2 FP** (antes 0,943 e 9 FP); M1 0 FP. Desalinhamento detectado em 10 s (antes 15 s).
- **Ressalva:** a M2 perdeu as janelas 64–69 (300–318 s, início do desbalanceamento; win_fail 8, crc_err 8) e a M1 perdeu 57, 58, 65 (crc_err 4), no mesmo intervalo nas duas → causa no notebook, provavelmente o *Reload Window* do VS Code (a extensão ESP‑IDF pode abrir as portas seriais). Por isso o atraso do desbalanceamento (3,6 s) não vale. Não recarregar o VS Code nem abrir monitor serial durante as rodadas.
- Latências com caudas maiores nesta rodada (p95 aquisição→fog 776/535 ms; fog→nuvem 654/877 ms), provavelmente pelos mesmos distúrbios (deploy e reload durante a rodada).
- O feeder não para no fim do cenário: encerrar com Ctrl+C ou `docker kill --signal=INT ia376-plant`.

## 2d. **Rodada de referência limpa** (sem TinyML) — 22/11 16:19 (`runs/mafaulda_replay_20261122_191914`)

Sistema reiniciado do zero (rodadas antigas em `runs_arquivo/`, InfluxDB zerado, placas religadas, VS Code fechado, relógio do Pi acertado); rodada sem interferência. **Referência para comparar com o TinyML.**

| | M1 ESP32 | M2 ESP32‑S3 |
|---|---|---|
| Extração (mediana / p95) | 105,7 / 106,1 ms | 97,1 / 97,7 ms |
| CPU (mediana) | 2,1 % | 1,9 % |
| Heap mínimo | 41,1 kB | 103,8 kB |
| Aquisição → fog (mediana / p95) | 93 / 126 ms | 80 / 108 ms |
| Fog → nuvem (mediana / p95) | 26 / 67 ms | 27 / 55 ms |
| RSSI | −47 dBm | −36 dBm |

- Detecção: M1 0 FP (380 janelas); M2 **P 0,983, R 0,975, F1 0,979, 2 FP, 0 eventos de falso alarme**; sistema (fog) idem.
- Atrasos: desbalanceamento **5,0 s** (a 10 g a velocidade passa de 4,5 mm/s → zona ISO D alarma antes da persistência); desalinhamento **10,0 s** (persistência, via `kurt_x`).
- Os 2 FP são a 1ª janela após o fim de cada falha (a liberação exige 2 janelas cruas normais) — esperado pelo replay offline.
- Janelas perdidas: 6–10 nas duas placas (partida do feeder, antes da linha de base) e 2 pares na M2 (19–20, 180–181); win_fail 5/7.
- Sem a assimetria de latência M1×M2 das rodadas anteriores: com a extração 3× mais rápida e sem distúrbios, as caudas caíram para ~0,1 s.

## 2e. **TinyML nas placas** — 22/11 22:29 (`runs/mafaulda_replay_20261123_012913`)

Classificador int8 (TFLite Micro, esp-tflite-micro 1.4.3) gravado nas duas placas; mesma rodada MaFaulDa da referência (2d).

**Modelo.** MLP 20→32→16→4 (1268 parâmetros), **3784 B em int8** (f32: 7020 B). Entrada = desvio de cada feature monitorada em relação à linha de base aprendida pela própria placa, `sinal(z)·ln(1+|z|)`, 20 features (sem as de corrente, sintética no replay) — ver `ml/zfeat.py`. Treino no L3 (contêiner `trainer`, TF 2.16 + `tf_keras`): sintético (4 classes) + MaFaulDa **só com rotações fora de 25–35 Hz**; a faixa 25–35 Hz (a do cenário) nunca entrou no treino.
- Por que z e não features brutas: com features brutas o modelo treinado no sintético classificou todo o normal real como desalinhamento (acurácia 0,15) — aprendeu a máquina, não a falha.
- Por que MaFaulDa no treino: só com sintético, o desalinhamento real ficava 0/178 (no MaFaulDa ele aparece na curtose, não no 2X do gerador).
- Papéis: o detector decide **se** há falha; o modelo diz **qual**. A inferência roda em toda janela, mas a classe só é publicada com o detector em suspeita/alarme (no normal, desvios de z 2,5–5 confundiam o modelo: 37 janelas normais da M1 viravam desalinhamento).
- Offline: int8 = f32 em todos os testes (sintético 99,2 %; MaFaulDa validação 94,6 %).

**Resultado nas placas (classe publicada, int8):** **408/408 janelas corretas** — normal 288/288 (M1 e M2), desbalanceamento 60/60, desalinhamento 60/60; as 2 janelas de falso alarme do detector (cauda pós‑falha) foram classificadas como "normal". Amostra: 1 rodada; resultado a confirmar com mais rodadas.

| | M1 ESP32 | M2 ESP32‑S3 |
|---|---|---|
| Inferência (mediana) | **1,05 ms** | **0,61 ms** |
| Extração | 106 ms | 97 ms |
| Heap mínimo | 23,4 kB (era 41,1) | 84,6 kB (era 103,8) |
| Firmware M2 | — | 0xEC6C0 B (~946 kB), 47 % livre |

- Detecção (detector, inalterado): M2 F1 0,975, 2 FP, atrasos 10 s / 10 s; M1 0 FP.
- Latências com caudas maiores que na 2d (p95 aquisição→fog ~0,4 s); não investigado.
- Ajustes necessários: conversão TFLite com `tf_keras` (o Keras 3 do TF 2.16 aborta com "missing attribute 'value'"); `numpy<2` no contêiner; include do esquema em `tensorflow/lite/micro/schema/` na esp-tflite-micro 1.4.3. A M2 foi gravada pela USB nativa (cabo da COM desconectado).

## 2f. 2ª rodada com TinyML, pelo roteiro de demonstração — 23/11 09:01 (`runs/mafaulda_replay_20261123_120136`)

Primeira rodada pelo `tools/demo.sh`, com o notebook `l0_ao_vivo.ipynb` aberto e a sincronização de relógio em laço.
- TinyML nas placas: **364/368 (98,9 %)** — normal 257/257, desbalanceamento 57/57, desalinhamento 50/54 (4 como "normal"). Detector M2: F1 0,973, 2 FP; M1 0 FP. Inferência 1,05 / 0,61 ms.
- **Transporte degradado:** janelas perdidas M1 17/225, M2 37/236 (crc_err até 22, win_fail até 24); latência aquisição→fog mediana 222/235 ms, p95 ~1,1 s (referência 2d: 93/80 ms, p95 ~0,12 s). Pior entre 09:08 e 09:13. O atraso do desalinhamento (19 s) vem de 2 janelas perdidas no início do episódio.
- Causa provável (não isolada): **CPU do notebook disputada** — notebook redesenhando a cada 2 s (~0,45 s de CPU por redesenho), Pi emulado e feeder; atrasos do feeder viram rajadas na serial → CRC. Na mesma rodada o laço de relógio falhou na maioria das tentativas (Pi levou 3–7 s para responder ao SSH).
- **Defeito na 1ª versão do `pi_clock.py`:** o Pi era acertado para a hora do momento do envio, errando pelo tempo de trânsito (segundos com o Pi ocupado). Antes da correção o Pi estava 0,36–0,95 s atrasado. Corrigido: medição estilo NTP (várias trocas, menor RTT) e ajuste aplicado como delta pelo próprio Pi; laço a cada 5 min.
- Visualização: redesenho só quando chega janela nova, espectro reduzido a ~1200 pontos e layout fixo (0,36 s por redesenho, no máximo 1 a cada 5 s).
- **Notebook travou (~10h)** na tentativa seguinte. Redução de carga: VM do Pi com 2 vCPU, 1 GB e `nice 10` (`RPI_CPUS`, `RPI_MEM`, `RPI_NICE`); notebook `l0_ao_vivo.ipynb` sem atualização automática (o usuário reroda a célula); janela `tools.l0_view` confere a cada 15 s; Grafana a cada 10 s; relógio a cada 5 min. O efeito de cada medida não foi isolado.
- Boot do Pi parou no modo de emergência (partição `/boot/efi` marcada como suja após desligamento abrupto). Corrigido com `nofail` no `fstab`; o roteiro envia Enter ao console se isso ocorrer e `tools/demo.sh --desligar` faz o poweroff limpo.

## 2g. Cenário sintético com TinyML (4 classes + causa comum), carga reduzida — 23/11 10:37 (`runs/demo_20261123_133720`)

Primeira rodada `demo` com o classificador nas placas; VM do Pi com 2 vCPU / 1 GB / nice 10, notebook sem atualização automática, Grafana a 10 s. **O notebook não travou.**
- **Transporte normal de novo:** janelas perdidas 3/326 (M1) e 3/302 (M2); latência aquisição→fog mediana / p95 102 / 356 ms (M1) e 74 / 211 ms (M2); fog→nuvem 87 / 226 e 96 / 312 ms. Extração 106 / 97 ms; inferência 1,05 / 0,61 ms; heap mínimo 29,9 / 93,2 kB.
- **Sistema (fog): P 1,000, R 0,972, F1 0,986, 0 FP.** Vibração externa (380–500 s, nas duas máquinas): 47 janelas classificadas como **causa comum**; nos nós, isoladamente, ela gerou 23 FP em cada um (1 evento) — é o caso que a regra de frota existe para resolver. Atrasos: desalinhamento 10 s, folga 10 s; desbalanceamento em rampa (0 → 0,5 em 300 s) acusado ao cruzar o limiar.
- **TinyML: 99,4 % (513/516) fora da vibração externa** — folga 32/32, desalinhamento 36/36, normal 374/374, desbalanceamento 71/74 (3 janelas do início da rampa como "normal"). Primeira vez que a classe **folga** roda nas placas. Com as 48 janelas de vibração externa: 95,2 % — nelas o nó vê um desvio real e o modelo o chama de desbalanceamento (20) ou desalinhamento (4); a decisão de sistema é do fog (causa comum).
- **Relógio:** o laço registrou "desvio" de +140 a +195 ms com incerteza de ±250–290 ms, e a correção não o reduzia — era viés de medida: o `date` levava ~0,2 s para iniciar no Pi emulado antes de ler o relógio. Corrigido em `rpi/pi_clock.py`: carimbo por `$EPOCHREALTIME` (sem criar processo), ajuste com leitura e gravação do relógio no mesmo processo, e correção só quando o desvio supera a incerteza (RTT/2). As latências desta rodada (medianas 74–102 ms, como na referência 2d) indicam que o relógio do Pi não estava deslocado de forma relevante.
- `tools/node_reset.py --status` mostrava "?" porque a placa publica também mensagens só com `{"online": 1}` no mesmo tópico; corrigido.

## 3. Correções feitas na integração com hardware

| Problema | Causa | Correção |
|---|---|---|
| M1 perdia 2–14 % das amostras por janela | FIFO de RX da UART a 2 Mbaud com só 8 B de folga | interrupção com 32 B, ciclo do nó em tarefa fixa no núcleo 1, `CONFIG_UART_ISR_IN_IRAM=y` (`sensor_link.cpp`, `main.cpp`) |
| Feeder respondia pedidos já abandonados | atendia todos os REQ em fila | atende só o mais recente (`sim/feeder.py`) |
| S3 travava após `cpu_start: Multicore app` | PSRAM octal ligada | PSRAM desligada (não é usada) em `sdkconfig.defaults.esp32s3` |
| USB nativa do S3 cai ao abrir a porta | reset por DTR/RTS | `SerialEndpoint.reopen()` no feeder e na `tools/link_probe.py` |
| 1º boot do Pi parado 75 min | modo de emergência esperando Enter | Enter no console; boot enxuto com `rpi/tune_boot.sh` |
| Grafana ignorava o painel novo | arquivos gravados pelo Claude ficam sem leitura para o contêiner | `chmod -R a+rX infra plant rpi/fog rpi/mosquitto` após cada atualização |
| Arquivos reenviados pelo Claude chegavam na versão antiga | reenvio pelo mesmo caminho intermediário entregava a cópia anterior | reenviar por caminho novo e **conferir lendo de volta** (feito para todos os arquivos em 22/11) |
| Chave SSH do Pi recusada (`bad permissions`) | `chmod -R a+rX` em `rpi/` inteira deixou `rpi/.ssh/id_rpi` legível por todos | `chmod 700 rpi/.ssh; chmod 600 rpi/.ssh/id_rpi`; o chmod de leitura passou a excluir `rpi/.ssh` |
| Tarefas L2 do VS Code falhavam (`usage: sudo`, `cd /opt/fog` no notebook) | aspas simples aninhadas nos `args` | comandos movidos para `rpi/l2.sh`, `rpi/fog_debug.sh`, `rpi/fog_resume.sh` |
| Relógio do Pi ~35 min atrasado | VM sob TCG perde tempo | `rpi/pi_clock.py` estilo NTP (delta aplicado no Pi), laço de 5 min na sessão tmux `rpi-clock`; antes, `date -s` com segundos inteiros (erro de até 1 s) |
| Pi parado no modo de emergência | `/boot/efi` (FAT) suja após desligamento abrupto da VM | `nofail` no `fstab`; `tools/demo.sh --desligar` (poweroff limpo); Enter automático no console se ocorrer |
| `plant` sem pandas | imagem antiga reaproveitada pelo `compose run` | `plant/run.sh` faz `docker compose build` antes de cada rodada |

## 4. Procedimento de operação

```bash
# terminal IDF (firmware)
export IDF_TOOLS_PATH=~/Documents/repos/IA376/.espressif
export IDF_PATH=$IDF_TOOLS_PATH/v6.0.2/esp-idf; . $IDF_PATH/export.sh
# M1: idf.py -p <porta M1> flash   ·   M2: idf.py -B build_s3 -D SDKCONFIG=sdkconfig.s3 flash -p <porta COM M2>

# L3 e L2
cd ~/Documents/projeto_final && chmod -R a+rX infra plant rpi/fog rpi/mosquitto
cd infra && docker compose up -d --build --remove-orphans && cd ..
tmux new -s rpi bash rpi/start_rpi.sh          # login pi / ia376; Ctrl-B D para sair do tmux
bash rpi/deploy_fog.sh                          # após mudar rpi/ ou infra/config

# rodada (L0 no contêiner plant; portas em plant/ports.env)
bash plant/run.sh demo              # ou: bash plant/run.sh mafaulda_replay
# avaliação (na raiz do projeto, .venv ativo)
RUN=$(ls -td runs/*/ | head -1)
python -m tools.export_influx --run $RUN
python -m sim.evaluate --run $RUN --node m1=$RUN/node_m1.csv --node m2=$RUN/node_m2.csv
```

Portas: M1 `usb-1a86_..._5AC9046113` · M2 COM (gravação/logs) `usb-1a86_..._5C85077290` · M2 USB (feeder) `usb-Espressif_USB_JTAG_serial_debug_unit_28:84:85:59:CE:78`. Pi: SSH `-i rpi/.ssh/id_rpi -p 2222 pi@localhost`; Cockpit https://localhost:9090; Grafana http://localhost:3000; `wan status|up|down|degrade <ms> [perda%]` no Pi.

## 5. Próximos passos

1. ~~Etapa 3: L0 em contêiner + MaFaulDa~~ (22/11). ~~Análise de features / 9 FP / assimetria~~ (22/11, `docs/analise_features.md`). Pendentes dela: portar α=0,5 + liberação ao firmware e validar; teste A/B `WIFI_PS_NONE`; relógio do Pi atrasou ~35 min (VM sob TCG): `fog_debug.sh` acerta com `date -s`, falta sincronização permanente.
2. **VS Code** (`ia376.code-workspace`): L1 (build/flash/monitor pela extensão ESP‑IDF) e L0 (breakpoints no feeder) validados. L2: Remote‑SSH completo falha no Pi emulado (`ServerOriginTimeout`); adotado attach com debugpy por túnel SSH (`rpi/fog_debug.sh` / `rpi/fog_resume.sh`, tarefas “L2: fog-service em modo depuração” e “L2: religar fog-service”) — **validado em 22/11** (parada em `Fleet.ingest`, `raw` de 168 B, pilha ingest ← on_message ← main). O anexo leva ~3,7 min no Pi emulado; rodada feita sob depuração não vale para o artigo. **Item 2 concluído.** JTAG da S3: opcional.
3. ~~Otimização da extração~~ (22/11: janela de Hann + momentos em inteiros; `test_core` OK, erro máx 2,8e‑6; 315→106 ms). Opção `EDGE_FEAT_LEGACY` no menuconfig e perfil por etapa no status MQTT (`p_*`) para o antes/depois. Rodada limpa feita (seção 2d).
4. ~~TinyML~~ (22/11, seção 2e). Antes: treinar/quantizar (`ml/`), gerar `main/model_data.h`, ativar o classificador int8 e repetir a rodada.
5. ~~`idf.py size` das duas placas~~ (23/11, seção 2, "Memória estática com TinyML"); figura da linha do tempo (`tools.plot_timeline`).
6. Para a demonstração sem internet: hotspot do notebook (`10.42.0.1`), reconfigurar SSID/senha/broker no `menuconfig` e regravar (passos em `docs/demo.md`).
7. **Demonstração (23/11, `docs/demo.md`)**: `bash tools/demo.sh` liga L3 → L2 → L1 → L0, roda e avalia (detector, frota e TinyML, em `runs/<rodada>/avaliacao.txt`); tarefas "DEMO: …" no VS Code. Espelho do L0 (`--tap`, padrão no `plant/run.sh`) lido por `notebooks/l0_ao_vivo.ipynb` / `tools/l0_view.py` (50 kHz × 3,2 kHz, espectros, int16 enviados). Relógio do Pi: `rpi/pi_clock.py` (estilo NTP, laço de 5 min na sessão tmux `rpi-clock`, registro em `rpi/clock.log`). Desligar: `bash tools/demo.sh --desligar`. Nova linha de base sem regravar: `tools/node_reset.py`. Testado em 23/11 (seção 2f); rodada `demo` com TinyML feita (seção 2g): transporte normal após a redução de carga.
