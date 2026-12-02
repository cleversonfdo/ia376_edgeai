#!/usr/bin/env bash
# Liga tudo na ordem das camadas (L3 → L2 → L1 → L0), roda um cenário e avalia.
#
#   bash tools/demo.sh                      # cenário mafaulda_replay (dados reais)
#   bash tools/demo.sh demo                 # cenário sintético (4 falhas + causa comum)
#   bash tools/demo.sh ao_vivo              # falhas injetadas ao vivo (MaFaulDa) por outro terminal:
#                                           #   .venv/bin/python -m tools.falha m2 desbalanceamento 25g
#   bash tools/demo.sh ao_vivo_sintetico    # idem com o gerador sintético (severidade 0..1)
#   bash tools/demo.sh --so-ligar           # só liga L3, L2 e confere as placas; sem rodada
#   bash tools/demo.sh --visualizador       # abre também a janela do L0 ao vivo (matplotlib)
#   bash tools/demo.sh --duracao 300        # encerra a rodada antes (segundos)
#   bash tools/demo.sh --desligar           # fim do dia: desliga o Pi com segurança e para a nuvem
#
# Durante a rodada: Grafana em http://localhost:3000 (admin / ia376) e o notebook
# notebooks/l0_ao_vivo.ipynb no VS Code. Ctrl+C encerra a rodada e segue para a
# avaliação. NÃO recarregue o VS Code durante a rodada (a extensão do ESP-IDF
# pode abrir as portas seriais e derrubar janelas).
set -uo pipefail
cd "$(dirname "$0")/.."

SC=mafaulda_replay; SO_LIGAR=0; VIEW=0; DUR=""; DESLIGAR=0
while [ $# -gt 0 ]; do
  case "$1" in
    --so-ligar) SO_LIGAR=1 ;;
    --visualizador) VIEW=1 ;;
    --duracao) DUR="$2"; shift ;;
    --desligar) DESLIGAR=1 ;;
    -h|--help) sed -n 2,17p "$0"; exit 0 ;;
    *) SC="$1" ;;
  esac; shift
done

PY=.venv/bin/python
step() { printf "\n\033[1m== %s ==\033[0m\n" "$*"; }
ok()   { printf "  \033[32m✓\033[0m %s\n" "$*"; }
info() { printf "  · %s\n" "$*"; }
fail() { printf "  \033[31m✗ %s\033[0m\n" "$*" >&2; exit 1; }

# --------------------------------------------------------------- desligar
if [ "$DESLIGAR" = 1 ]; then
  step "Desligando"
  docker kill --signal=INT ia376-plant >/dev/null 2>&1 && info "rodada encerrada"
  # desligar a VM de uma vez (fechar o terminal, desligar o notebook) deixa a
  # partição de boot "suja" e o próximo boot pode parar no modo de emergência
  bash rpi/l2.sh stop && ok "rpi-fog desligado"
  tmux kill-session -t rpi 2>/dev/null || true
  (cd infra && docker compose stop >/dev/null 2>&1) && ok "nuvem parada (dados preservados)"
  exit 0
fi

# ------------------------------------------------------------ verificações
step "Verificações"
for c in docker tmux python3 curl ssh; do command -v $c >/dev/null || fail "falta o comando '$c'"; done
[ -x "$PY" ] || fail "ambiente .venv não encontrado (python3 -m venv .venv && .venv/bin/pip install -r requirements.txt)"
[ -f "sim/scenarios/$SC.json" ] || fail "cenário não encontrado: sim/scenarios/$SC.json"
source plant/ports.env
[ -e "$P_M1" ] || fail "M1 (ESP32) não encontrada em $P_M1 — placa conectada?"
[ -e "$P_M2" ] || fail "M2 (ESP32-S3) não encontrada em $P_M2 — USB nativo conectado?"
if docker ps -q --filter name=ia376-plant | grep -q .; then fail "já há uma rodada no ar (docker kill --signal=INT ia376-plant)"; fi
ok "placas conectadas, Docker e .venv disponíveis"

# ---------------------------------------------------------------- L3 nuvem
step "L3 — nuvem (InfluxDB, Grafana, ingestor)"
# o Grafana roda com outro usuário: precisa ler os painéis (não mexer em rpi/.ssh)
chmod -R a+rX infra plant rpi/fog rpi/mosquitto 2>/dev/null
(cd infra && docker compose up -d --remove-orphans >/dev/null 2>&1) || fail "docker compose up falhou (cd infra && docker compose up -d)"
for i in $(seq 1 60); do curl -sf http://localhost:3000/api/health >/dev/null && break; sleep 2; done
curl -sf http://localhost:3000/api/health >/dev/null || fail "Grafana não respondeu"
ok "Grafana: http://localhost:3000  (admin / ia376)"

# ------------------------------------------------------------------ L2 fog
step "L2 — rpi-fog (Raspberry Pi emulado)"
bash rpi/l2.sh start | sed 's/^/  · /'
printf "  · aguardando o boot (até ~6 min)"
bash rpi/l2.sh wait || fail "o rpi-fog não respondeu (console: tmux attach -t rpi)"
python3 rpi/pi_clock.py | sed 's/^/  · relógio: /' || info "AVISO: relógio não sincronizado agora; o laço tenta a cada 60 s"
svc=$(ssh -i rpi/.ssh/id_rpi -p 2222 -o UserKnownHostsFile=rpi/.ssh/known_hosts -o BatchMode=yes pi@localhost \
      "systemctl is-active mosquitto fog-service" 2>/dev/null | tr '\n' ' ')
[ "$svc" = "active active " ] || fail "serviços do Pi: '$svc' (rode: bash rpi/deploy_fog.sh)"
ok "Mosquitto e fog-service ativos; relógio do Pi conferido a cada 5 min (rpi/clock.log)"

# ---------------------------------------------------------------- L1 placas
step "L1 — placas (status pelo MQTT)"
sleep 3   # dá tempo de as placas reconectarem ao broker do Pi
$PY -m tools.node_reset --status 2>&1 | sed 's/^/  · /'

if [ "$SO_LIGAR" = 1 ]; then
  step "Pronto (sem rodada)"
  info "rodada: bash tools/demo.sh   ·   log do fog: bash rpi/l2.sh log   ·   no fim: bash tools/demo.sh --desligar"
  exit 0
fi

if $PY -m tools.node_reset > /tmp/ia376_reset.txt 2>&1; then
  grep "linha de base" /tmp/ia376_reset.txt | sed 's/^/  · /'
  ok "placas reaprendem o normal no início da rodada (~1,5 min, faixa azul no Grafana)"
else
  info "AVISO: não consegui pedir nova linha de base ($(tail -1 /tmp/ia376_reset.txt)); religue as placas pelo USB se quiser começar limpo"
fi

# ------------------------------------------------------------- L0 rodada
step "L0 — rodada '$SC'"
AO_VIVO=0; [[ "$SC" == ao_vivo* ]] && AO_VIVO=1
if [ "$AO_VIVO" = 1 ]; then
  # sem roteiro: roda até o Ctrl+C (ou --duracao)
  [ -n "$DUR" ] || DUR=86400
  if [ "$SC" = ao_vivo ]; then
    $PY -m tools.falha preparar 2>&1 | sed 's/^/  · /' || fail "não consegui indexar os arquivos de rolamento (dataset/underhang)"
  fi
else
  [ -n "$DUR" ] || DUR=$($PY -c "from sim.scenario import Scenario; print(int(Scenario('sim/scenarios/$SC.json').duration) + 10)")
fi
command -v xdg-open >/dev/null && xdg-open "http://localhost:3000/d/ia376-frota" >/dev/null 2>&1 &
info "Grafana aberto no navegador"
info "dados gerados: notebooks/l0_ao_vivo.ipynb no VS Code (rode de novo a célula \"Janela atual\" para atualizar)"
if [ "$VIEW" = 1 ]; then
  $PY -m tools.l0_view >/dev/null 2>&1 &
  info "janela do L0 ao vivo aberta"
fi
if [ "$AO_VIVO" = 1 ]; then
  info "sem roteiro: as máquinas giram normais até você injetar uma falha; Ctrl+C encerra e segue para a avaliação"
  info "espere a linha de base (~1,5 min, faixa azul no Grafana) e, em OUTRO terminal, na pasta do projeto:"
  if [ "$SC" = ao_vivo ]; then
    cat <<'EOT'
      .venv/bin/python -m tools.falha m2 desbalanceamento 25g
      .venv/bin/python -m tools.falha m2 desalinhamento horizontal 1.0mm   (ou vertical 1.27mm)
      .venv/bin/python -m tools.falha m2 rolamento esfera                  (fora das classes do modelo)
      .venv/bin/python -m tools.falha m1 m2 vibracao_externa               (causa comum)
      .venv/bin/python -m tools.falha m2 normal        ·   status   ·   niveis
EOT
  else
    cat <<'EOT'
      .venv/bin/python -m tools.falha m2 desbalanceamento 0.4 [--rampa 120]
      .venv/bin/python -m tools.falha m2 desalinhamento 0.4   ·   m2 folga 0.4
      .venv/bin/python -m tools.falha m1 m2 vibracao_externa               (causa comum)
      .venv/bin/python -m tools.falha m2 normal        ·   status
EOT
  fi
else
  info "duração: ${DUR} s (Ctrl+C encerra antes e segue para a avaliação)"
fi
echo

T0=$(date +%s)
STOP=0
trap 'STOP=1' INT
bash plant/run.sh "$SC" < /dev/null &
FEED=$!
while kill -0 $FEED 2>/dev/null && [ $STOP = 0 ]; do
  el=$(( $(date +%s) - T0 ))
  [ $el -ge "$DUR" ] && break
  if [ $(( el % 60 )) -eq 0 ] && [ $el -gt 0 ]; then
    if [ "$AO_VIVO" = 1 ]; then printf "  · %d s\n" "$el"; else printf "  · %d/%d s\n" "$el" "$DUR"; fi
  fi
  sleep 1
done
docker kill --signal=INT ia376-plant >/dev/null 2>&1
wait $FEED 2>/dev/null
trap - INT
for i in $(seq 1 20); do docker ps -q --filter name=ia376-plant | grep -q . || break; sleep 1; done
ok "rodada encerrada após $(( $(date +%s) - T0 )) s"

# ------------------------------------------------------------- avaliação
step "Avaliação"
RUN=$(ls -td runs/*/ | head -1); RUN=${RUN%/}
info "pasta: $RUN"
$PY -m tools.export_influx --run "$RUN" 2>&1 | sed 's/^/  · /'
$PY -m sim.evaluate --run "$RUN" --node m1="$RUN/node_m1.csv" --node m2="$RUN/node_m2.csv" 2>&1 \
  | grep -v "^Firmware (Tabela II)" | tee "$RUN/avaliacao.txt"
echo
$PY -m tools.ml_score "$RUN" 2>&1 | tee -a "$RUN/avaliacao.txt"
if [ -f "$RUN/injecoes.csv" ]; then
  echo
  $PY -m tools.falha relatorio --run "$RUN" 2>&1 | tee -a "$RUN/avaliacao.txt"
fi
echo
ok "resumo salvo em $RUN/avaliacao.txt"
info "para encerrar o dia: bash tools/demo.sh --desligar (desliga o Pi com segurança)"
