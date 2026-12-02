# VS Code: uma janela para L0–L3 e outra para o Pi

| Camada | Onde abrir | O que dá para fazer |
|---|---|---|
| L0 (planta) | `ia376.code-workspace`, pasta "IA376" | rodar o `plant`; **depurar o feeder** (breakpoints no MaFaulDa, na reamostragem e no envio) |
| L1 (ESP32) | mesmo workspace, pasta "L1 · firmware ESP32" | IntelliSense, compilar, gravar e monitorar M1/M2; **depurar a M2 por JTAG** |
| L2 (rpi‑fog) | **segunda janela**, Remote‑SSH em `rpi-fog` | editar e **depurar o `fog-service` dentro do Pi**; log, estado do enlace |
| L3 (nuvem) | tarefas do workspace + navegador | subir e logs do Docker; Grafana em http://localhost:3000 |

## 1. Instalar (uma vez)

1. VS Code pelo `.deb` do site oficial. A versão **snap** tem limitações conhecidas com o instalador do ESP-IDF.
2. Abra `~/Documents/projeto_final/ia376.code-workspace` (**File → Open Workspace from File**). O VS Code oferece instalar as extensões recomendadas: aceite. São elas ESP‑IDF, C/C++, Python, Python Debugger, Remote‑SSH e Docker.
3. **ESP-IDF já instalado:** o workspace já aponta para ele (`idf.currentSetup` em `ia376.code-workspace`). Tarefas, configurações de depuração e ajustes ficam todos nesse arquivo. Confira com **F1 → ESP-IDF: Doctor Command**. Se a extensão insistir em abrir o instalador, use **F1 → ESP-IDF: Select Current ESP-IDF Version** e escolha `…/IA376/.espressif/v6.0.2/esp-idf`.
4. **IntelliSense do firmware:** depois de um build (tarefa "L1 M1: compilar e gravar"), o `build/compile_commands.json` passa a existir e o C/C++ resolve os cabeçalhos do IDF.

## 2. Tarefas (Terminal → Run Task…)

| Tarefa | Faz |
|---|---|
| L3: subir nuvem · L3: log do ingestor | Docker da nuvem |
| L2: ligar rpi-fog · L2: console do Pi · L2: implantar fog | VM no tmux (não morre com o terminal), console, deploy |
| L2: estado · log do fog-service · enlace FORA/NORMAL | via SSH, sem entrar no Pi |
| L1 M1/M2: compilar e gravar · monitor · sonda do barramento | `idf.py` com o ambiente já carregado |
| L0: rodada demo · L0: rodada MaFaulDa | `plant/run.sh` |
| Avaliar última rodada | export + avaliação + figura |

## 3. Depurar o L0 (feeder) no notebook

**Run and Debug** (Ctrl+Shift+D):
- **L0: feeder MaFaulDa (placas reais)**: com as placas ligadas e o `plant` parado, porque a porta é uma só. Breakpoints úteis:
  - `sim/sources.py`, em `MaFaulDaSource.window`: `seg` (50 kHz bruto), `g` e `mic` (reamostrados) e `vib` (contagens do ADXL345);
  - `sim/feeder.py`, em `MachineFeeder.serve`: a janela inteira antes de ser fatiada em blocos de 20 ms.
- **SIL completo (feeder + 2 nós virtuais)**: o sistema inteiro **sem placas**. Os nós virtuais publicam no Pi pela porta 1883. Para seguir passo a passo o cálculo das features e do detector, use o `sim/virtual_node.py`.

Se um breakpoint segurar o feeder por mais de ~1 s, a placa desiste daquela janela e pede outra. Isso é normal durante a depuração.

## 4. Depurar a M2 (ESP32‑S3) por JTAG

A USB nativa do S3 tem JTAG embutido, no mesmo cabo do barramento.
1. Uma vez, regras de udev do OpenOCD:
   ```bash
   sudo cp ~/Documents/repos/IA376/.espressif/tools/openocd-esp32/*/openocd-esp32/share/openocd/contrib/60-openocd.rules /etc/udev/rules.d/
   sudo udevadm control --reload-rules && sudo udevadm trigger
   ```
2. A M2 usa outra pasta de build. Em **F1 → ESP-IDF: Open Project Configuration**, crie o perfil "M2" (pasta de build `build_s3`, sdkconfig `sdkconfig.s3`, alvo `esp32s3`) e selecione‑o na barra de status.
3. **F1 → ESP-IDF: Select OpenOCD Board Configuration** → *ESP32‑S3 chip (via builtin USB‑JTAG)*.
4. Breakpoint (por exemplo, em `main.cpp` depois de `ex.compute()`) → **F5 / ESP-IDF: Debug**.

Os nomes dos menus podem variar um pouco entre versões da extensão. Enquanto a placa estiver parada num breakpoint, o feeder e o fog veem o nó em silêncio. A M1 (DevKit V1) não tem JTAG: nela, só logs.

## 5. Pi (L2): depurar o fog-service

**Opção A, recomendada (leve):** o código fica no notebook e só o depurador roda no Pi.
1. Uma vez: **L2: implantar fog** (instala o `debugpy` no venv do Pi).
2. **Run Task → L2: fog-service em modo depuração (porta 5678)**. Ela para o serviço e espera o depurador, com um túnel SSH na porta 5678.
3. Breakpoint em `rpi/fog/fog_service.py` (por exemplo, `d = PL.unpack(raw)` em `Fleet.ingest`) → **Run and Debug → L2: anexar ao fog-service no Pi → F5**.
4. Ao terminar: Shift+F5, Ctrl+C no terminal da tarefa e **Run Task → L2: religar fog-service**.

**Opção B (VS Code inteiro dentro do Pi, via Remote‑SSH):** funciona, mas o servidor do VS Code é pesado para o Pi emulado e pode estourar o tempo (`ServerOriginTimeout`). Passos abaixo, para quando quiser editar direto no Pi.

### Opção B

1. `~/.ssh/config` com o bloco `Host rpi-fog` (ver `rpi/README.md`).
2. **F1 → Remote‑SSH: Connect to Host… → rpi-fog** → *Open Folder* `/opt/fog`. A primeira conexão é lenta (emulação).
3. Instale a extensão **Python** *no lado remoto* (o VS Code oferece).
4. **Run and Debug → L2: fog-service (depurar no Pi)**: para o serviço systemd, roda o fog sob o depurador e o religa ao terminar. Breakpoint em `Fleet.ingest` para ver cada mensagem e a decisão da frota.

Edite o código em `rpi/fog/` no notebook e rode **L2: implantar fog**, que leva também a configuração de depuração (`rpi/fog/vscode/` → `/opt/fog/.vscode`). Edite direto no Pi só para experimentos.
