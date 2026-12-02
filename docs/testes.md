# Roteiro de testes

Ordem sugerida: cada etapa valida uma camada antes de somar a próxima.
Todos os comandos são executados na raiz do projeto, com o ambiente Python ativo.

## 1. Núcleo do firmware no PC (2 min, sem placa, sem Docker)

Prova que o C++ do nó calcula o mesmo que o Python.
Comandos em `firmware/README.md`, seção "Testes no PC".
Esperado: `OK`, estados e zonas 100% iguais.

## 2. Sistema sem placas e sem Docker (4 min)

```bash
python -m tools.run_sil --fast --no-mqtt
```
Esperado: `runs/demo_sil_<data>/` com `truth.csv`, `node_m1.csv`, `node_m2.csv`,
`report.json` e `fig_timeline.pdf`; F1 de sistema entre ≈ 0,97 e 0,98 (varia um pouco entre rodadas) e no máximo uma janela normal confirmada como falha.

## 3. Nuvem (L3) no Docker e fog (L2) no rpi-fog

```bash
cd infra && docker compose up -d --build --remove-orphans && docker compose ps && cd ..
bash rpi/start_rpi.sh          # outro terminal: console do Pi (rpi/README.md)
bash rpi/deploy_fog.sh         # na primeira vez ou após mudar o código do fog
```
- Grafana em http://localhost:3000 (admin / ia376) → pasta IA376 → painel "IA376 — Manutenção preditiva na borda".
- InfluxDB em http://localhost:8086 (admin / ia376-admin).
- Registro de modelos: http://localhost:8080/manifest.json deve responder.
- Pi: `ssh -i rpi/.ssh/id_rpi -p 2222 pi@localhost`; Cockpit em https://localhost:9090; `wan status` mostra a ponte para a nuvem.

Depois, o sistema completo sem placas, publicando no fog:
```bash
python -m tools.run_sil --fast
```
O painel deve mostrar: aprendendo → normal; causa comum na vibração externa (as duas
máquinas); falhas confirmadas só na M2; motores parados no fim.

Recursos do Pi (para o artigo), dentro do `rpi-fog` durante a rodada:
```bash
systemd-cgtop -n 3 -d 5          # CPU e memória por serviço (mosquitto, fog-service)
free -m
```
(o Cockpit mostra o mesmo em gráfico). CPU emulada = limite superior pessimista; RAM é representativa.

## 4. Primeira gravação das placas

Ver `firmware/README.md` ("Compilar e gravar"). Antes, no `idf.py menuconfig`:
SSID, senha e `mqtt://<IP do notebook>:1883`. Liberar a porta 1883 no firewall do notebook.

Teste de vida (uma placa): rode o feeder só com ela e confira, no Grafana, o
estado "aprendendo" e depois "normal".
```bash
python -m sim.feeder --scenario sim/scenarios/demo.json --ep m1=serial:<porta>:2000000
```

## 5. Rodada com as duas placas (≈ 28 min)

```bash
python -m sim.feeder --scenario sim/scenarios/demo.json --run-dir runs/hw_demo \
  --ep m1=serial:<porta DevKit>:2000000 --ep m2=serial:<porta USB OTG do S3>:2000000
# ao terminar (Ctrl+C):
python -m tools.export_influx --run runs/hw_demo
python -m sim.evaluate --run runs/hw_demo --node m1=runs/hw_demo/node_m1.csv --node m2=runs/hw_demo/node_m2.csv
python -m tools.plot_timeline --run runs/hw_demo --node m1=runs/hw_demo/node_m1.csv --node m2=runs/hw_demo/node_m2.csv
```
Saídas para o artigo: `report.json` (Tabela III), `resources.json` (Tabela II),
`fig_timeline.pdf` (Fig. 2). Acrescente `idf.py size` de cada placa à Tabela II.

## 6. Nuvem fora do ar (resiliência)

Durante a rodada, no `rpi-fog`:
```bash
wan down          # enlace L2→L3 caído (só a porta 1884; ESP32 e SSH seguem normais)
wan status
# ... alguns minutos ...
wan up
```
Esperado: nós e fog continuam decidindo normalmente (`sudo journalctl -fu fog-service`);
a ponte do Mosquitto guarda as mensagens em fila e as entrega quando o enlace volta.
No Grafana, o painel "Enlace fog → nuvem" fica vermelho durante a queda e o trecho é
preenchido depois (os pontos levam o horário de chegada ao fog); `lat_fog_to_cloud_ms`
mostra o tempo em fila. Enlace ruim em vez de caído: `wan degrade 300 5` (+300 ms, 5 % de perda).

## 7. Ajuste remoto dos limiares (colaboração vertical)

Edite `infra/config/node_config.json` (ex.: `"z_limit": 4.0`) e reimplante no fog:
```bash
bash rpi/deploy_fog.sh
```
O fog publica a configuração retida e o nó aplica no ciclo seguinte, sem regravar
(no S3, o log mostra `config: z=4.00 ...`). Para nova linha de base inclua `"reset_baseline": true`
e depois retire.

## 8. Dados reais (MaFaulDa)

```bash
python -m tools.extract_mafaulda
bash plant/run.sh mafaulda_replay --run-dir runs/hw_mfd
```
A primeira janela de cada classe demora: o feeder mede a rotação de cada arquivo pelo
tacômetro e guarda em `dataset/index.json`.

## 9. TinyML

Ver `ml/README.md`: gerar dataset → treinar (TensorFlow) → `model_data.h` →
`menuconfig` → "Usar classificador" → gravar → repetir a etapa 5.
