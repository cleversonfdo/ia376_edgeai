"""Diagnóstico do barramento de sensor emulado (PC <-> nó), uma placa por vez.

Atende só o pedido (REQ) mais recente, entrega algumas janelas sintéticas
normais e mostra, com carimbo de tempo:
  - cada REQ recebido (id) e cada janela entregue;
  - as linhas de log do nó que chegam pela mesma porta (ex.: "janela falhou (...)");
  - o intervalo entre o fim de cada janela (WIN_END) e o REQ seguinte.

Leitura do intervalo (ciclo de 5 s, janela de 2 s):
  ~3 s  -> janela aceita (o nó esperou o resto do ciclo)
  ~1 s  -> janela rejeitada (o nó esperou 1 s e pediu de novo)
  ~0 s  -> o nó já tinha desistido desse pedido (resposta atrasada)

Uso (feche o feeder e o idf.py monitor antes):
    python -m tools.link_probe --ep serial:/dev/serial/by-id/<porta>:2000000
    python -m tools.link_probe --ep tcp:5001            # com sim.virtual_node
"""
from __future__ import annotations

import argparse
import csv
import io
import re
import threading
import time
from pathlib import Path

from sim import protocol as P
from sim.feeder import TRUTH_FIELDS, MachineFeeder, make_endpoint
from sim.scenario import Scenario

# linha de log do ESP-IDF, com ou sem cores ANSI: "W (1234) edge: texto"
LOG_RE = re.compile(rb"([EWI]) \((\d+)\) ([\w-]+): ([ -~]*?)(?:\x1b\[0m)?\r?\n")


class LogScanner:
    """Extrai linhas de log de texto misturadas aos frames binários."""

    def __init__(self):
        self.buf = bytearray()
        self.pos = 0

    def feed(self, chunk: bytes) -> list[str]:
        self.buf += chunk
        out = []
        for m in LOG_RE.finditer(self.buf, self.pos):
            lvl, t, tag, msg = (g.decode(errors="replace") for g in m.groups())
            out.append(f"{lvl} ({t}) {tag}: {msg}")
            self.pos = m.end()
        if len(self.buf) > 65536:          # mantém só o fim
            cut = len(self.buf) - 4096
            del self.buf[:cut]
            self.pos = max(0, self.pos - cut)
        return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ep", required=True, help="serial:DEV:BAUD | tcp:PORTA")
    ap.add_argument("--machine", default="m1")
    ap.add_argument("--scenario", default=str(Path(__file__).resolve().parents[1] / "sim/scenarios/demo.json"))
    ap.add_argument("--windows", type=int, default=4, help="janelas a entregar")
    ap.add_argument("--tail", type=float, default=8.0, help="segundos ouvindo depois da última janela")
    ap.add_argument("--wait", type=float, default=30.0, help="tempo máximo esperando o primeiro REQ")
    a = ap.parse_args()

    ep = make_endpoint(a.ep)
    scen = Scenario(a.scenario)
    truth = csv.DictWriter(io.StringIO(), fieldnames=TRUTH_FIELDS, extrasaction="ignore")
    # t0 no passado distante não importa: no início do demo a máquina está ligada e normal
    mf = MachineFeeder(a.machine, ep, scen, time.time(), truth, threading.Lock())
    dec, logs = P.Decoder(), LogScanner()

    t0 = time.monotonic()
    ts = lambda: f"{time.monotonic() - t0:7.3f}s"
    print(f"{ts()} ouvindo {ep.name} (máquina {a.machine})")

    served, t_end, gaps = 0, None, []
    deadline = t0 + a.wait
    while True:
        now = time.monotonic()
        if served >= a.windows and now - t_end > a.tail:
            break
        if served == 0 and now > deadline:
            print(f"{ts()} nenhum REQ em {a.wait:.0f} s: porta errada, monitor aberto ou nó sem firmware")
            break
        try:
            chunk = ep.read()
        except OSError as e:     # USB nativa do S3 some e volta quando o chip reinicia
            print(f"{ts()} conexão perdida ({e.__class__.__name__}); reabrindo a porta")
            ok = ep.reopen() if hasattr(ep, "reopen") else False
            print(f"{ts()} porta {'reaberta' if ok else 'não voltou'}")
            if not ok:
                break
            dec = P.Decoder()
            continue
        if not chunk:
            continue
        for line in logs.feed(chunk):
            print(f"{ts()} [log do nó] {line}")
        reqs = [P.REQ.unpack(f.payload)[0] for f in dec.feed(chunk) if f.type == P.T_REQ]
        if not reqs:
            continue
        for r in reqs:
            gap = "" if t_end is None else f"  ({time.monotonic() - t_end:.2f} s após o último WIN_END)"
            print(f"{ts()} REQ {r}{gap}")
            if t_end is not None and len(gaps) < served:
                gaps.append(time.monotonic() - t_end)
        if len(reqs) > 1:
            print(f"{ts()}   ({len(reqs) - 1} pedido(s) antigo(s) ignorado(s))")
        if served >= a.windows:
            continue
        rid = reqs[-1]
        t_s = time.monotonic()
        mf.serve(rid, P_DUR_S)
        t_end = time.monotonic()
        served += 1
        print(f"{ts()} janela {served} entregue para REQ {rid} em {t_end - t_s:.2f} s")

    print("\nresumo")
    print(f"  janelas entregues: {served}   erros de CRC no PC: {dec.crc_errors}")
    if gaps:
        print("  intervalo WIN_END -> próximo REQ: " + ", ".join(f"{g:.2f}" for g in gaps) + " s")
        ok = sum(2.0 <= g <= 4.5 or g >= 12 for g in gaps)
        print(f"  {ok}/{len(gaps)} janela(s) com cara de aceitas (~3 s; ~13 s com motor parado)")


P_DUR_S = 2.0

if __name__ == "__main__":
    main()
