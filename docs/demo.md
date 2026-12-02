# Ligar tudo e demonstrar

Um comando sobe as quatro camadas na ordem (L3 → L2 → L1 → L0), roda um cenário e avalia:

```bash
cd ~/Documents/projeto_final
bash tools/demo.sh                 # dados reais (MaFaulDa), ~19 min de rodada
bash tools/demo.sh demo            # cenário sintético (4 falhas + causa comum), ~29 min
bash tools/demo.sh ao_vivo         # falhas injetadas ao vivo pelo terminal (ver abaixo)
bash tools/demo.sh --so-ligar      # só liga L3 e L2 e mostra o status das placas
bash tools/demo.sh --duracao 300   # rodada mais curta (s)
```

No VS Code, as mesmas opções estão em **Run Task → DEMO: …**.

## O que o roteiro faz

| Etapa | Camada | O que acontece | Onde ver |
|---|---|---|---|
| 1 | — | confere placas, Docker, `.venv` e se não há rodada no ar | terminal |
| 2 | **L3** | `docker compose up` (InfluxDB, Grafana, ingestor) e espera o Grafana | http://localhost:3000 (admin / ia376) |
| 3 | **L2** | liga o rpi-fog (se desligado), espera o boot (~6 min; se parar no modo de emergência, envia Enter ao console), acerta o relógio e o confere a cada 5 min | `tmux attach -t rpi` (console), `rpi/clock.log` |
| 4 | **L1** | mostra o status de cada placa (modelo, extração, RSSI) e pede nova linha de base | terminal; Grafana (faixa azul = aprendendo) |
| 5 | **L0** | roda o cenário no contêiner `plant`, com o espelho para visualização | notebook `notebooks/l0_ao_vivo.ipynb` |
| 6 | — | encerra a rodada, exporta do InfluxDB e avalia (detector, frota e TinyML) | `runs/<rodada>/avaliacao.txt` |

Ctrl+C durante a rodada encerra antes e segue para a avaliação.

**No fim do dia:** `bash tools/demo.sh --desligar` (ou **DEMO: desligar tudo**). Desliga o Pi com `poweroff` e para a nuvem. Desligar a VM de uma vez (fechar o terminal, desligar o notebook com o Pi ligado) deixa a partição de boot marcada como suja; em 23/11 isso fez o Pi parar no modo de emergência. A `/boot/efi` agora tem `nofail` no `fstab`, então o boot não trava mais por isso, mas o desligamento limpo continua sendo o caminho certo.

## Falhas injetadas ao vivo

Em vez de um roteiro gravado, as duas máquinas giram normais por tempo indeterminado e a falha entra quando você manda, por um segundo terminal:

```bash
bash tools/demo.sh ao_vivo              # fonte: MaFaulDa (medições reais)
bash tools/demo.sh ao_vivo_sintetico    # fonte: gerador sintético (severidade 0..1)

# em OUTRO terminal, na pasta do projeto, depois da linha de base (~1,5 min, faixa azul no Grafana):
.venv/bin/python -m tools.falha m2 desbalanceamento 25g
.venv/bin/python -m tools.falha m2 desalinhamento horizontal 1.0mm     # ou: vertical 1.27mm
.venv/bin/python -m tools.falha m2 rolamento esfera                    # ou: gaiola | pista
.venv/bin/python -m tools.falha m1 m2 vibracao_externa                 # causa comum
.venv/bin/python -m tools.falha m2 normal                              # remove (ou: todas normal)
.venv/bin/python -m tools.falha status                                 # o que está ativo
.venv/bin/python -m tools.falha niveis                                 # níveis disponíveis
```

| Falha | Rodada `ao_vivo` (MaFaulDa) | Rodada `ao_vivo_sintetico` |
|---|---|---|
| desbalanceamento | arquivos reais, 6–35 g | severidade 0..1 (`--rampa s` opcional) |
| desalinhamento | arquivos reais, horizontal 0,5–2,0 mm, vertical 0,51–1,90 mm | severidade 0..1 |
| folga | não existe no dataset (recusado) | severidade 0..1 |
| rolamento | underhang, 0 g: esfera, gaiola, pista externa — **fora das 4 classes do modelo** | não existe no gerador (recusado) |
| vibração externa | componente sintética (2 mm/s, 24 Hz) somada ao sinal real | sintético |

**Como chega ao Grafana:** o comando grava `runs/<rodada>/controle.json` (o contêiner do L0 não tem rede; a pasta da rodada é o canal) e o feeder troca o sinal daquela máquina na janela seguinte (≤ 5 s; no MaFaulDa, depois de ler os arquivos). O detector confirma em ~10 s e o TinyML dá a classe.

**Rotação:** só entram arquivos de 25–35 Hz (faixa que nunca entrou no treino do modelo) e, entre eles, os 3 de rotação mais próxima da linha de base daquela máquina (mediana do tacômetro nas janelas normais já entregues). Assim a placa vê a falha, não uma mudança de rotação. `--arquivos N` muda a quantidade.

**Registro:** cada comando vai para `runs/<rodada>/injecoes.csv`; cada janela entregue leva no `truth.csv` o rótulo (`label`, `bearing` para rolamento), a descrição (`inj`) e o número da injeção (`inj_seq`). Ao encerrar com Ctrl+C, a avaliação sai como nas outras rodadas e acrescenta, por injeção, o tempo do comando até a 1ª janela com falha e até o alarme no nó, o veredito da frota e as classes publicadas pelo TinyML (`tools.falha relatorio`).

**Primeira vez com rolamento:** `tools/demo.sh ao_vivo` mede a rotação dos arquivos de `dataset/underhang/*/0g` e grava `dataset/index_underhang.json` (~1 min, uma vez só; ou `python -m tools.falha preparar`).

**Honestidade da demonstração:** com MaFaulDa, o sinal é medição real gravada; o que é decidido ao vivo é qual falha entra, em qual máquina e quando. O modelo não aprende em tempo real: a inferência roda na placa (~1 ms) sobre o desvio em relação à linha de base aprendida pela própria placa; o modelo é treinado offline no L3. No rolamento, o detector deve acusar (o sinal sai da linha de base), mas o modelo é obrigado a escolher uma das 4 classes que conhece: a classe publicada não é um acerto.

## Tela da demonstração

| Janela | Mostra |
|---|---|
| **Notebook** `notebooks/l0_ao_vivo.ipynb` (VS Code; atualiza quando você roda de novo a célula **Janela atual**) | o L0 gerando os dados: sinal do MaFaulDa a 50 kHz, a reamostragem para 3,2 kHz, o espectro antes/depois (corte em 1,6 kHz, harmônicas 1X/2X/3X) e as contagens int16 enviadas às placas; o sinal sintético na M1 do cenário `demo` |
| **VS Code**: `firmware/edge_node/main/` | o código das placas (L1); log da M2 pela porta COM (**L1 M2: monitor**) |
| **VS Code**: `rpi/fog/fog_service.py` | o código do Pi (L2); **L2: log do fog-service** ou breakpoint ao vivo (**L2: fog-service em modo depuração**) |
| **Grafana** | estado de cada nó, veredito da frota, classe do TinyML, velocidade ISO 20816, z, latências e enlace |

O notebook só **lê** `runs/<rodada>/tap/`: o feeder grava a última janela de cada máquina por outra thread, depois de entregá-la à placa, descartando janelas se atrasar, para não atrasar a resposta às placas (a gravação em si é leve; o que pesa é a CPU usada para desenhar — ver Cuidados). Para desligar: `NO_TAP=1 bash plant/run.sh …`.

Sem Jupyter, a mesma visualização abre numa janela: **Run Task → DEMO: janela do L0 ao vivo** (`.venv/bin/python -m tools.l0_view`; se a janela não abrir, `sudo apt install python3-tk`).

## Primeira vez

```bash
.venv/bin/pip install -r requirements.txt     # inclui ipykernel (notebook)
```
No VS Code, instale a extensão **Jupyter** (recomendada pelo workspace) e, ao abrir o notebook, escolha o kernel **.venv**.

## Cuidados

- Não recarregue o VS Code nem abra o monitor da M1 durante a rodada: a extensão do ESP-IDF pode abrir as portas seriais e derrubar janelas (visto em 22/11).
- O feeder não para sozinho no fim do cenário; o roteiro encerra após a duração do cenário (+10 s).
- Relógio do Pi: a VM emulada atrasa quando o notebook está ocupado (chegou a 35 min). `rpi/pi_clock.py` mede o desvio como o NTP (várias trocas, fica a de menor tempo de ida e volta) e a correção é aplicada pelo próprio Pi, de modo que o tempo de trânsito não entra no acerto. Roda no início e a cada 5 min (sessão tmux `rpi-clock`); cada linha de `rpi/clock.log` traz o desvio antes, o ajuste, o desvio depois e a incerteza (±RTT/2).
- Carga do notebook: o Pi emulado, o feeder, o Grafana e a visualização dividem a CPU. Depois que o notebook travou (23/11 ~10h): a VM do Pi passou a 2 vCPU, 1 GB e prioridade baixa (`nice 10`; mudar com `RPI_CPUS`, `RPI_MEM`, `RPI_NICE`), o Grafana atualiza a cada 10 s, o relógio é conferido a cada 5 min e o notebook não atualiza mais sozinho. Na rodada de 23/11 09:01 (notebook redesenhando a cada 2 s + sincronização falhando), as placas perderam 16 % das janelas (erros de CRC na serial) e a latência subiu (mediana 222 ms contra 93 ms). Se ainda houver perdas de janela ou lentidão, feche o notebook e deixe só o Grafana.

## Sem internet (apresentação fora de casa) — hotspot do notebook

Desde 23/11 as placas estão configuradas para o hotspot do notebook (SSID `ia376`, senha `ia376demo`, broker `mqtt://10.42.0.1:1883`), que funciona em qualquer lugar e sem internet. A configuração da rede de casa ficou guardada em `firmware/edge_node/sdkconfig.casa` e `sdkconfig.s3.casa`.

```bash
# 1. hotspot (uma vez; a ESP32 só enxerga 2,4 GHz). Depois, basta ligá-lo em Configurações → Wi-Fi
nmcli dev wifi hotspot ssid ia376 password ia376demo band bg
ip -4 addr | grep 10.42.0.1          # o notebook tem de estar neste IP

# 2. gravar as duas placas (terminal IDF, em firmware/edge_node)
idf.py -p <porta M1> flash
idf.py -B build_s3 -D SDKCONFIG=sdkconfig.s3 flash -p <porta COM M2>

# 3. conferir
bash tools/demo.sh --so-ligar        # as duas placas devem aparecer online
```

- Com o hotspot ligado, o Wi-Fi do notebook sai da rede de casa (sem internet, a menos que esteja no cabo). O projeto não precisa de internet: Docker, VM do Pi, Grafana e dataset são locais; o horário das janelas vem do relógio do notebook (feeder) e o do Pi é acertado pelo notebook.
- O QEMU repassa a porta 1883 em todas as interfaces, então o broker do Pi atende no hotspot sem mudança.
- Voltar à rede de casa: `cp sdkconfig.casa sdkconfig && cp sdkconfig.s3.casa sdkconfig.s3` e gravar de novo.
- Trocar a senha do hotspot: mude nos dois `sdkconfig*` (`CONFIG_EDGE_WIFI_PASS`) ou no `menuconfig` e no `nmcli`, e grave de novo.
