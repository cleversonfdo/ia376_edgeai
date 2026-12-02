#!/usr/bin/env python3
"""Acerta o relógio do rpi-fog pelo do notebook, como o NTP faz.

Por quê: a VM sob emulação (TCG) perde tempo quando a CPU do notebook está
ocupada (já atrasou 35 min). O fog carimba a chegada de cada mensagem com o
relógio dele (rx_fog_ms) e as placas usam o relógio do notebook, então um erro
de relógio entra direto na latência medida.

Como (só biblioteca padrão; uma sessão SSH por sincronização):
  1. várias trocas "que horas são?" com o Pi; para cada uma, desvio =
     hora_do_Pi - ponto médio (envio, resposta). Fica a troca de menor tempo
     de ida e volta (RTT): a incerteza do desvio é no máximo RTT/2;
  2. se o desvio passar de 20 ms E da incerteza (RTT/2), o PRÓPRIO Pi soma a
     correção ao relógio dele (lê e grava o relógio em sequência). Assim o tempo
     que a mensagem leva para chegar, que no Pi emulado e ocupado chega a
     segundos, não entra no acerto; e um desvio menor que a incerteza não é
     "corrigido" (seria corrigir ruído de medida);
  3. mede de novo e registra o desvio residual.

    python3 rpi/pi_clock.py              # uma vez
    python3 rpi/pi_clock.py --loop 120   # a cada 120 s (sessão tmux rpi-clock)
Registro: rpi/clock.log (desvio antes, ajuste, desvio depois, RTT mínimo).
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SSH = ["ssh", "-i", str(HERE / ".ssh/id_rpi"), "-p", "2222",
       "-o", f"UserKnownHostsFile={HERE / '.ssh/known_hosts'}",
       "-o", "ConnectTimeout=20", "-o", "BatchMode=yes", "pi@localhost"]
# Servidor mínimo no Pi (bash): "t" -> hora atual; "s <delta>" -> relógio += delta; "q" -> sai.
# - A hora vem de $EPOCHREALTIME (variável interna do bash): sem criar processo,
#   o carimbo sai logo que a pergunta chega. Com `date` (versão anterior) o Pi
#   emulado levava ~0,2 s para criar o processo antes de ler o relógio, o que
#   aparecia como um "desvio" falso de +0,2 s.
# - O ajuste lê e grava o relógio em sequência dentro do mesmo processo
#   (clock_gettime + clock_settime): o tempo para iniciar sudo/python não entra.
REMOTE = ("bash -c 'echo pronto; while read c a; do case $c in "
          "t) echo $EPOCHREALTIME;; "
          "s) sudo python3 -c \"import sys,time; c=time.CLOCK_REALTIME; "
          "time.clock_settime(c, time.clock_gettime(c)+float(sys.argv[1]))\" $a && echo ok || echo erro;; "
          "*) exit;; esac; done'")
THRESH_S = 0.020   # e só corrige se o desvio for maior que a incerteza (RTT/2)


class Session:
    def __init__(self):
        self.p = subprocess.Popen(SSH + [REMOTE], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, bufsize=1)
        if self.p.stdout.readline().strip() != "pronto":
            raise RuntimeError("sem resposta")

    def ask(self, line: str) -> str:
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()
        return self.p.stdout.readline().strip()

    def offset(self, n: int = 7):
        """(desvio do Pi em s, RTT em s) da troca mais rápida."""
        best = None
        for _ in range(n):
            t1 = time.time()
            pi = float(self.ask("t"))
            t2 = time.time()
            s = (pi - (t1 + t2) / 2, t2 - t1)
            if best is None or s[1] < best[1]:
                best = s
        return best

    def close(self):
        try:
            self.p.stdin.write("q\n")
            self.p.stdin.flush()
            self.p.wait(timeout=10)
        except Exception:
            self.p.kill()


def sync_once() -> dict | None:
    try:
        s = Session()
    except Exception:
        return None
    try:
        before, rtt = s.offset()
        applied = 0.0
        if abs(before) > max(THRESH_S, rtt / 2):
            if s.ask(f"s {-before:.6f}") != "ok":
                return None
            applied = -before
        after, rtt2 = s.offset()
        return {"before_s": before, "applied_s": applied, "after_s": after, "rtt_s": min(rtt, rtt2)}
    except Exception:
        return None
    finally:
        s.close()


def log(r: dict | None) -> str:
    ts = datetime.now().isoformat(timespec="seconds")
    if r is None:
        msg = f"{ts} sem resposta do rpi-fog"
    else:
        msg = (f"{ts} desvio_antes={r['before_s'] * 1e3:+.1f} ms  ajuste={r['applied_s'] * 1e3:+.1f} ms  "
               f"depois={r['after_s'] * 1e3:+.1f} ms  (±{r['rtt_s'] * 1e3 / 2:.1f} ms)")
    with open(HERE / "clock.log", "a") as f:
        f.write(msg + "\n")
    return msg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--loop", type=float, default=0, help="repete a cada N segundos")
    a = ap.parse_args()
    if not a.loop:
        r = sync_once()
        print(log(r))
        sys.exit(0 if r else 1)
    while True:
        log(sync_once())
        time.sleep(a.loop)


if __name__ == "__main__":
    main()
