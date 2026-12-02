#!/usr/bin/env bash
# Roda o L0 (feeder) no contêiner "plant", alimentando as duas placas.
#
#   bash plant/run.sh demo                 # sim/scenarios/demo.json (sintético)
#   bash plant/run.sh mafaulda_replay      # dados reais (usa dataset/ automaticamente)
#   bash plant/run.sh ao_vivo              # injeção ao vivo (python -m tools.falha ...); ao_vivo_sintetico
#   bash plant/run.sh demo --run-dir runs/hw_x   # argumentos extras vão para o feeder
#
# Ctrl+C encerra. As saídas ficam em runs/ (mesmo formato de antes).
# Por padrão grava o espelho para visualização (runs/<rodada>/tap/, lido por
# notebooks/l0_ao_vivo.ipynb e tools/l0_view.py); NO_TAP=1 desliga.
set -euo pipefail
cd "$(dirname "$0")"
source ./ports.env
SC="${1:?uso: bash plant/run.sh <cenário> [args do feeder]}"; shift
[ -f "../sim/scenarios/$SC.json" ] || { echo "cenário não encontrado: sim/scenarios/$SC.json" >&2; exit 1; }
for p in "$P_M1" "$P_M2"; do [ -e "$p" ] || { echo "porta ausente: $p (placa conectada?)" >&2; exit 1; }; done
if command -v fuser >/dev/null && fuser "$P_M1" "$P_M2" >/dev/null 2>&1; then
  echo "porta em uso por outro programa (monitor/sonda/feeder?):" >&2; fuser -v "$P_M1" "$P_M2" >&2 || true; exit 1
fi
mkdir -p ../runs
# contêiner que sobrou de uma execução interrompida (as portas já estão livres,
# então não há feeder rodando dentro dele)
docker rm -f ia376-plant >/dev/null 2>&1 || true
# reconstrói se o Dockerfile mudou (com cache, é instantâneo quando nada mudou)
docker compose build -q plant
export HOST_UID="$(id -u)" HOST_GID="$(id -g)" DIALOUT_GID="$(getent group dialout | cut -d: -f3)"
extra=()
# MaFaulDa: cenários de replay e o ao_vivo (o ao_vivo_sintetico não precisa)
[[ "$SC" == mafaulda* || "$SC" == ao_vivo ]] && extra+=(--mafaulda dataset)
[ "${NO_TAP:-0}" = 1 ] || extra+=(--tap)
tty=()
[ -t 0 ] || tty=(-T)      # chamado sem terminal (ex.: tools/demo.sh em segundo plano)
exec docker compose run "${tty[@]}" --rm --name ia376-plant plant \
  --scenario "sim/scenarios/$SC.json" \
  --ep "m1=serial:$P_M1:$BAUD" --ep "m2=serial:$P_M2:$BAUD" \
  "${extra[@]}" "$@"
