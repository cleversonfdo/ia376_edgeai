"""Compara a saída do C++ (out.csv) com a referência Python (ref.csv)."""
import sys

import numpy as np
import pandas as pd

ref, got = pd.read_csv(sys.argv[1]), pd.read_csv(sys.argv[2])
feats = [c for c in ref.columns if c not in ("win", "state", "iso_zone", "z_max", "z_arg", "persist")]
worst = []
for c in feats:
    a, b = ref[c].to_numpy(float), got[c].to_numpy(float)
    if c.endswith("_db") or c.startswith("aud_"):
        err = np.abs(a - b)                      # dB: erro absoluto
        tol = 0.05
    else:
        err = np.abs(a - b) / (np.abs(a) + 1e-6)  # relativo
        tol = 1e-3
    worst.append((c, float(err.max()), tol, int(np.argmax(err))))
bad = [w for w in worst if w[1] > w[2]]
for c, e, tol, i in sorted(worst, key=lambda w: -w[1] / w[2])[:8]:
    print(f"{c:12s} erro máx {e:.2e} (tol {tol:g}) na janela {i}")
same_state = (ref.state == got.state).mean()
same_zone = (ref.iso_zone == got.iso_zone).mean()
dz = np.abs(ref.z_max - got.z_max) / (ref.z_max.abs() + 1e-3)
print(f"estados iguais: {same_state:.1%}  zonas iguais: {same_zone:.1%}  erro rel. máx z: {dz.max():.2e}")
print("OK" if not bad and same_state == 1 and same_zone == 1 else f"DIVERGÊNCIAS: {[b[0] for b in bad]}")
print(f"tempo médio no PC (features+detector+áudio): {got.t_us.mean():.0f} µs")
