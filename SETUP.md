# Preparar um notebook novo

Checklist do zero até a demonstração. Vale para Linux (recomendado) e Windows;
diferenças indicadas onde existem.

## 1. Copiar o projeto

Copie a pasta `projeto_final/` inteira. A pasta `dataset/` (MaFaulDa, ~5,8 GB em
`.tgz`) só é necessária para o replay de dados reais e para o teste do modelo no
MaFaulDa; o resto do sistema funciona sem ela.

## 2. Instalar

| Ferramenta | Versão | Para quê |
|---|---|---|
| Python | 3.10 a 3.12 | simulador, feeder, nó virtual, avaliação, ML |
| QEMU arm64 + cloud-image-utils | `qemu-system-arm qemu-efi-aarch64 qemu-utils cloud-image-utils` | fog (L2): VM `rpi-fog` (ver `rpi/README.md`) |
| Docker + Compose v2 | Docker Desktop (Windows) ou docker-ce (Linux) | nuvem (L3) |
| ESP-IDF | 5.1 ou mais novo | compilar e gravar as placas |
| (opcional) TensorFlow | 2.x | treino do modelo int8 (`ml/train.py`) |
| (opcional) LaTeX | TeX Live / Overleaf | artigo |

Ambiente Python, na raiz do projeto:
```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Linux: para acessar as portas seriais sem sudo,
`sudo usermod -aG dialout $USER` e faça logout/login.

## 3. Conferir sem placas (10 min)

```bash
python -m tools.run_sil --fast --no-mqtt         # só Python
cd infra && docker compose up -d --build --remove-orphans && cd ..   # nuvem (L3)
bash rpi/start_rpi.sh                            # fog (L2), outro terminal
python -m tools.run_sil --fast                   # Python + fog + nuvem; acompanhe no Grafana
```
Grafana: http://localhost:3000 (admin / ia376). Detalhes em `docs/testes.md`.

## 4. Rede

- As ESP32 e o notebook precisam estar na **mesma rede Wi-Fi** (2,4 GHz).
- Descubra o IP do notebook: `ip addr` (Linux) ou `ipconfig` (Windows).
- A porta **1883** do notebook é repassada pelo QEMU ao broker do `rpi-fog`.
- Libere a porta **1883/TCP** no firewall
  (Linux com ufw: `sudo ufw allow 1883/tcp`; Windows: regra de entrada no Firewall do Defender).
- Rede de celular (hotspot) costuma funcionar e evita bloqueios da rede da universidade.

## 5. Gravar as placas

Em `firmware/edge_node/` (detalhes em `firmware/README.md`):
1. `idf.py set-target esp32` → `idf.py menuconfig` → "Nó de borda IA376": SSID, senha,
   `mqtt://<IP do notebook>:1883` → `idf.py build flash -p <porta da DevKit>`.
2. Mesmo processo para o S3 com `-B build_s3 -D SDKCONFIG=sdkconfig.s3 set-target esp32s3`,
   gravando pela porta **USB OTG**.
3. Feche o `idf.py monitor` antes de rodar o feeder (a porta precisa ficar livre).

Portas: Linux `ls /dev/serial/by-id/`; Windows: Gerenciador de Dispositivos → Portas (COM).
No Windows o endpoint fica, por exemplo, `--ep m1=serial:COM5:2000000`.

## 6. Cabos

2 cabos USB **de dados**: DevKit V1 e S3 (conector USB OTG). Opcional: um terceiro no
conector USB UART do S3 para ver os logs. Não ligue o 3,3 V da protoboard nas placas.

## 7. Rodar a demonstração

```bash
python -m sim.feeder --scenario sim/scenarios/demo.json --run-dir runs/hw_demo \
  --ep m1=serial:<porta DevKit>:2000000 --ep m2=serial:<porta USB OTG do S3>:2000000
```
Depois: `tools.export_influx`, `sim.evaluate` e `tools.plot_timeline` (ver `docs/testes.md`, etapa 5).

## Problemas comuns

| Sintoma | Causa provável |
|---|---|
| Feeder não recebe pedido (`REQ`) | monitor ainda aberto na porta; porta errada (no S3, use a USB OTG) |
| Placa reinicia ao abrir a porta | normal na primeira abertura em algumas placas; o feeder já desliga DTR/RTS |
| Nada no Grafana | IP do broker errado no menuconfig; firewall bloqueando 1883; rede diferente; `rpi-fog` desligado; ponte fog→nuvem fora (`wan status` no Pi) |
| `start_rpi.sh`: porta 1883 ocupada | outro broker no notebook (ex.: um Mosquitto antigo); pare-o |
| `win_fail` subindo no status | cabo ruim ou hub sem fonte; tente outra porta USB do notebook |
| Placa não aparece no PC | cabo só de carga |
