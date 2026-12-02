#!/usr/bin/env bash
# Atalhos do L2 (rpi-fog) usados pelas tarefas do VS Code. Os comandos remotos
# ficam aqui para evitar aspas aninhadas nos "args" das tarefas.
#   bash rpi/l2.sh start|stop|status|log|wan-down|wan-up|clock|clock-loop|wait
set -euo pipefail
cd "$(dirname "$0")/.."
SSH=(ssh -i rpi/.ssh/id_rpi -p 2222 -o UserKnownHostsFile=rpi/.ssh/known_hosts pi@localhost)
case "${1:-}" in
  start)
    if tmux has-session -t rpi 2>/dev/null; then echo "rpi-fog já está rodando (tmux rpi)"
    else tmux new -d -s rpi bash rpi/start_rpi.sh
         echo "rpi-fog subindo (~6 min). Console: tarefa \"L2: console do Pi\""; fi
    # relógio: sincronização contínua numa sessão tmux própria
    tmux has-session -t rpi-clock 2>/dev/null || tmux new -d -s rpi-clock bash rpi/l2.sh clock-loop ;;
  status)   "${SSH[@]}" "systemctl is-active mosquitto fog-service; wan status; date" ; echo "notebook: $(date)" ;;
  log)      exec "${SSH[@]}" -t "sudo journalctl -n 30 -fu fog-service" ;;
  wan-down) "${SSH[@]}" "wan down; wan status" ;;
  wan-up)   "${SSH[@]}" "wan up; sleep 20; wan status" ;;
  clock)    python3 rpi/pi_clock.py ;;      # acerta o relógio do Pi (precisão de ms) e mostra o desvio
  wait)     # espera o SSH do Pi responder (boot emulado: ~6 min)
    sent=0
    for i in $(seq 1 120); do
      "${SSH[@]}" -o ConnectTimeout=5 -o BatchMode=yes true 2>/dev/null && { echo " rpi-fog pronto"; exit 0; }
      # boot parado no modo de emergência (ex.: VM desligada sem poweroff)? Com a
      # conta root bloqueada, um Enter no console faz o boot seguir.
      if tmux capture-pane -p -t rpi 2>/dev/null | tail -8 | grep -qiE "emergency mode|sulogin|maintenance"; then
        if [ $sent -lt 2 ]; then
          echo; echo "  ! o Pi parou no modo de emergência; enviando Enter ao console para o boot seguir"
          tmux send-keys -t rpi Enter; sent=$((sent+1)); sleep 20
        fi
      fi
      printf "."; sleep 5
    done; echo; echo "rpi-fog não respondeu em 10 min (console: tmux attach -t rpi)" >&2; exit 1 ;;
  stop)     # desligamento limpo (evita o modo de emergência no próximo boot)
    tmux kill-session -t rpi-clock 2>/dev/null || true
    if "${SSH[@]}" -o ConnectTimeout=10 -o BatchMode=yes "sudo systemctl poweroff" 2>/dev/null; then
      printf "  desligando o rpi-fog"
      for i in $(seq 1 36); do pgrep -f "qemu-system-aarch64 -name rpi-fog" >/dev/null || { echo " ok"; exit 0; }; printf "."; sleep 5; done
      echo; echo "a VM não terminou em 3 min; veja: tmux attach -t rpi" >&2; exit 1
    else
      echo "rpi-fog não respondeu ao SSH; se estiver travado: tmux attach -t rpi (Ctrl-A X encerra)" >&2; exit 1
    fi ;;
  clock-loop) exec python3 rpi/pi_clock.py --loop "${CLOCK_EVERY_S:-60}" ;;   # registro em rpi/clock.log; o Pi emulado atrasa ~0,35 ms/s (≈20 ms por minuto)
  *) echo "uso: bash rpi/l2.sh start|stop|status|log|wan-down|wan-up|clock|clock-loop|wait" >&2; exit 2 ;;
esac
