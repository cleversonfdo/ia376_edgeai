#!/usr/bin/env bash
# Controle do enlace L2 -> L3 ("internet" entre o rpi-fog e a nuvem).
# Instalado no Pi como /usr/local/bin/wan. Afeta SÓ o tráfego que sai para o
# broker da nuvem (porta 1884); os ESP32 e o SSH não são tocados.
#
#   wan status
#   wan degrade 200 5     # +200 ms de atraso, 5 % de perda
#   wan down              # enlace caído (100 % de perda)
#   wan up                # enlace normal
set -euo pipefail
export PATH="$PATH:/usr/sbin:/sbin"   # tc fica em /usr/sbin, fora do PATH do usuário pi

PORT=1884
IF="$(ip route show default | awk '{print $5; exit}')"

clear() { sudo tc qdisc del dev "$IF" root 2>/dev/null || true; }

shape() {   # $1 = parâmetros do netem
  clear
  sudo tc qdisc add dev "$IF" root handle 1: prio bands 4
  # a banda 4 só recebe o que o filtro manda: o resto segue sem alteração
  sudo tc qdisc add dev "$IF" parent 1:4 handle 40: netem $1
  sudo tc filter add dev "$IF" protocol ip parent 1:0 prio 1 u32 \
    match ip dport "$PORT" 0xffff flowid 1:4
}

bridge() {  # estado publicado pelo próprio Mosquitto (notifications da ponte): 1 = conectada
  local s; s="$(timeout 3 mosquitto_sub -t ia376/fog/bridge_state -C 1 2>/dev/null || true)"
  echo "ponte para a nuvem: ${s:-?} (1 = conectada, 0 = fora)"
}

case "${1:-status}" in
  up)      clear; echo "enlace L2->L3: normal" ;;
  down)    shape "loss 100%"; echo "enlace L2->L3: FORA (fila na ponte do Mosquitto)" ;;
  degrade) shape "delay ${2:-200}ms ${3:+loss ${3}%}"; echo "enlace L2->L3: +${2:-200} ms, perda ${3:-0} %" ;;
  status)
    echo "interface: $IF   porta da nuvem: $PORT"
    tc qdisc show dev "$IF" | grep -q netem && tc qdisc show dev "$IF" | grep netem || echo "sem degradação (normal)"
    bridge ;;
  *) echo "uso: wan status | up | down | degrade <atraso_ms> [perda_%]" >&2; exit 2 ;;
esac
