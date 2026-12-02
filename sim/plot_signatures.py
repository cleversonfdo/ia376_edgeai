"""Gera a figura de validação do gerador: espectros de velocidade por falha.

Uso:  python -m sim.plot_signatures  [saida.png]
"""
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from . import config as C
from . import features as F
from .signal_model import G, MachineModel, MachineState


def vel_spectrum(vib_counts, ax):
    g = vib_counts[:, ax].astype(float) * C.VIB_LSB_G
    g -= g.mean()
    n = C.N_FFT_VIB
    r2 = F.power_to_rms2(F.welch_power(g, n), n) * (G * 1e3) ** 2
    f = np.arange(len(r2)) * C.FS_VIB / n
    v = np.zeros_like(r2)
    v[1:] = np.sqrt(r2[1:]) / (2 * np.pi * f[1:])
    return f, v


def main(out="docs/fig/sim_assinaturas.png"):
    m = MachineModel("m2", seed=7)
    cases = [("Saudável", {}), ("Desbalanceamento (0,5)", {"unbalance": 0.5}),
             ("Desalinhamento (0,5)", {"misalignment": 0.5}), ("Folga (0,5)", {"looseness": 0.5})]
    fig, axs = plt.subplots(len(cases), 2, figsize=(9, 8), sharex="col")
    for i, (name, fl) in enumerate(cases):
        st = MachineState(load=0.6)
        st.faults.update(fl)
        w = m.window(st)
        fr = st.f_rot()
        for j, (ax_i, lab) in enumerate(((0, "radial x"), (2, "axial z"))):
            f, v = vel_spectrum(w["vib"], ax_i)
            a = axs[i, j]
            a.plot(f, v, lw=0.8, color="#1f4e79")
            for k in (0.5, 1, 2, 3):
                a.axvline(k * fr, color="#c55a11", lw=0.5, ls=":")
            a.set_xlim(0, 200)
            a.set_ylim(0, 6)
            a.set_ylabel("mm/s RMS")
            a.set_title(f"{name} — {lab}", fontsize=9)
    for a in axs[-1]:
        a.set_xlabel("Frequência (Hz)  [linhas: 0,5x, 1x, 2x, 3x]")
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    print("figura salva em", out)


if __name__ == "__main__":
    main(*sys.argv[1:])
