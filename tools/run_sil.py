"""Roda o sistema inteiro SEM as placas (software-in-the-loop), em qualquer SO.

Sobe o feeder (sensores emulados) e dois nós virtuais (M1, M2) que publicam no
MQTT do fog, exatamente como as ESP32 fariam. Use para validar o Docker, o
Grafana e a avaliação antes de gravar as placas.

    python -m tools.run_sil                       # tempo real, ciclo de 5 s (~28 min)
    python -m tools.run_sil --fast                # roteiro 10x mais rápido (~3 min)
    python -m tools.run_sil --no-mqtt --fast      # sem Docker: só gera logs e avalia

Ao final (ou com Ctrl+C) roda sim.evaluate e tools.plot_timeline na pasta da rodada.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="sim/scenarios/demo.json")
    ap.add_argument("--mqtt", default="localhost", help="host do broker do fog")
    ap.add_argument("--no-mqtt", action="store_true")
    ap.add_argument("--fast", action="store_true", help="roteiro 10x mais rápido (ciclo 0,5 s)")
    ap.add_argument("--mafaulda", default=None, help="raiz do MaFaulDa extraído (cenário de replay)")
    a = ap.parse_args()

    py = sys.executable
    import json
    scen = json.loads((ROOT / a.scenario).read_text())
    dur = max(e["t"] + e.get("dur", 0) for e in scen["events"])
    scale = 10.0 if a.fast else 1.0
    cycle, idle = (0.5, 1.5) if a.fast else (5.0, 15.0)
    run = ROOT / "runs" / f"{scen['name']}_sil_{datetime.now():%Y%m%d_%H%M%S}"
    run.mkdir(parents=True)

    feeder = [py, "-m", "sim.feeder", "--scenario", a.scenario, "--run-dir", str(run),
              "--ep", "m1=tcp:5001", "--ep", "m2=tcp:5002", "--time-scale", str(scale)]
    if a.fast:
        feeder.append("--no-pace")
    if a.mafaulda:
        feeder += ["--mafaulda", a.mafaulda]
    procs = [subprocess.Popen(feeder, cwd=ROOT)]
    time.sleep(2)
    for m, port in (("m1", 5001), ("m2", 5002)):
        cmd = [py, "-m", "sim.virtual_node", "--machine", m, "--feeder", f"localhost:{port}",
               "--cycle", str(cycle), "--idle-cycle", str(idle), "--log", str(run / f"node_{m}.csv")]
        if not a.no_mqtt:
            cmd += ["--mqtt", a.mqtt]
        procs.append(subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL))
    wall = dur / scale + 10
    print(f"\nrodada em {run}\nduração prevista: {wall / 60:.1f} min (Ctrl+C encerra antes)\n")
    try:
        time.sleep(wall)
    except KeyboardInterrupt:
        pass
    for p in procs:
        p.terminate()
    time.sleep(1)
    nodes = ["--node", f"m1={run / 'node_m1.csv'}", "--node", f"m2={run / 'node_m2.csv'}"]
    subprocess.run([py, "-m", "sim.evaluate", "--run", str(run), *nodes], cwd=ROOT)
    subprocess.run([py, "-m", "tools.plot_timeline", "--run", str(run), *nodes], cwd=ROOT)


if __name__ == "__main__":
    main()
