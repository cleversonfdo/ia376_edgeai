"""Gera janelas de teste e a saída de referência do Python.

    python firmware/edge_node/test/make_vectors.py /tmp/vec   (na raiz do projeto)
Produz vectors.bin (entrada do test_core) e ref.csv (saída esperada).
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from sim import features as F  # noqa: E402
from sim import detector as D  # noqa: E402
from sim.signal_model import MachineModel, MachineState  # noqa: E402

out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
out.mkdir(parents=True, exist_ok=True)
m = MachineModel("m2", seed=5)
seq = [MachineState(load=0.6) for _ in range(24)]
seq += [MachineState(load=0.9) for _ in range(3)]
for sev in np.linspace(0.05, 0.6, 6):
    s = MachineState(load=0.6); s.faults["unbalance"] = sev; seq.append(s)
for _ in range(2):
    seq.append(MachineState(running=False))
s = MachineState(load=0.6); s.faults["misalignment"] = 0.5; seq += [s] * 3
s = MachineState(load=0.6); s.faults["looseness"] = 0.5; seq += [s] * 3
s = MachineState(load=0.6); s.faults["broken_bar"] = 1.0; seq.append(s)
s = MachineState(load=0.6, ext_vib=2.0); seq.append(s)

det = D.Detector()
rows = []
with open(out / "vectors.bin", "wb") as fb:
    for i, st in enumerate(seq):
        w = m.window(st)
        fb.write(np.array([len(w["vib"]), len(w["cur"]), len(w["aud"])], "<u4").tobytes())
        fb.write(w["vib"].astype("<i2").tobytes())
        fb.write(w["cur"].astype("<i2").tobytes())
        fb.write(w["aud"].astype("<i2").tobytes())
        f = F.extract(w)
        v = F.to_vector(f)
        d = det.update(v, f["running"])
        rows.append({"win": i, "state": d["state"], "iso_zone": d["iso_zone"],
                     "z_max": d["z_max"], "z_arg": F.FEATURE_NAMES[d["z_arg"]],
                     "persist": d["persist"], **dict(zip(F.FEATURE_NAMES, v))})
pd.DataFrame(rows).to_csv(out / "ref.csv", index=False)
print(len(rows), "janelas ->", out)
