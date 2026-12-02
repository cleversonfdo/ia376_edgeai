"""Figura 2 do artigo: z máximo e estado de cada máquina ao longo do roteiro,
com o gabarito sombreado (falha injetada, vibração externa, motor parado).

    python -m tools.plot_timeline --run runs/<rodada> \
        --node m1=runs/<rodada>/node_m1.csv --node m2=runs/<rodada>/node_m2.csv \
        --out artigo/fig_timeline.pdf

Funciona com o log do nó virtual ou com o export do InfluxDB (tools.export_influx).
Saída em PDF vetorial pequeno (o INDIN limita o artigo a 2 MB).
"""
from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

FAULTS = ("unbalance", "misalignment", "looseness", "broken_bar")
SHADE = {"unbalance": ("#F0997B", "Unbalance"), "misalignment": ("#AFA9EC", "Misalignment"),
         "looseness": ("#5DCAA5", "Looseness"), "broken_bar": ("#ED93B1", "Broken bar"),
         "ext": ("#FAC775", "External vibration"), "parado": ("#D3D1C7", "Motor stopped")}
STATE_COLOR = {0: "#888780", 1: "#378ADD", 2: "#639922", 3: "#EF9F27", 4: "#E24B4A"}


def spans(t, mask):
    """Intervalos contínuos onde mask é verdadeiro."""
    out, start = [], None
    for ti, m in zip(t, mask):
        if m and start is None:
            start = ti
        if not m and start is not None:
            out.append((start, ti)); start = None
    if start is not None:
        out.append((start, t[-1]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--node", action="append", required=True, help="m1=arquivo.csv")
    ap.add_argument("--out", default=None)
    ap.add_argument("--zlim", type=float, default=3.0)
    ap.add_argument("--zmax-plot", type=float, default=30.0, help="corte do eixo z (log)")
    a = ap.parse_args()
    truth = pd.read_csv(Path(a.run) / "truth.csv")
    nodes = [s.partition("=")[::2] for s in a.node]
    fig, axs = plt.subplots(len(nodes), 1, figsize=(7.0, 1.7 * len(nodes) + 0.6), sharex=True)
    axs = np.atleast_1d(axs)
    used = set()
    for ax, (m, f) in zip(axs, nodes):
        d = truth[truth.machine == m].merge(pd.read_csv(f), on="win_id").sort_values("t_rel_s")
        t = d.t_rel_s.to_numpy() / 60.0
        for key in FAULTS:
            for s, e in spans(t, (d.label == key).to_numpy()):
                ax.axvspan(s, e, color=SHADE[key][0], alpha=0.45, lw=0); used.add(key)
        for s, e in spans(t, (d.ext_vib > 0).to_numpy()):
            ax.axvspan(s, e, color=SHADE["ext"][0], alpha=0.45, lw=0); used.add("ext")
        for s, e in spans(t, (d.label == "parado").to_numpy()):
            ax.axvspan(s, e, color=SHADE["parado"][0], alpha=0.6, lw=0); used.add("parado")
        z = np.clip(d.z_max.to_numpy(), 0.1, a.zmax_plot)
        ax.plot(t, z, color="#444441", lw=0.7)
        ax.scatter(t, z, c=[STATE_COLOR.get(int(s), "#888780") for s in d.state], s=6, zorder=3, lw=0)
        ax.axhline(a.zlim, color="#E24B4A", lw=0.8, ls="--")
        ax.set_yscale("log")
        ax.set_ylim(0.1, a.zmax_plot * 1.2)
        ax.set_ylabel(f"{m.upper()}  $z_t$")
        ax.grid(alpha=0.3, lw=0.4)
    axs[-1].set_xlabel("Scenario time (min)")
    from matplotlib.patches import Patch
    from matplotlib.lines import Line2D
    handles = [Patch(color=SHADE[k][0], alpha=0.5, label=SHADE[k][1]) for k in SHADE if k in used]
    handles += [Line2D([], [], color="#E24B4A", ls="--", label=f"Threshold z={a.zlim:g}"),
                *[Line2D([], [], marker="o", ls="", color=STATE_COLOR[k], label=n, ms=4)
                  for k, n in ((1, "Learning"), (2, "Normal"), (3, "Suspect"), (4, "Alarm"))]]
    fig.legend(handles=handles, loc="upper center", ncol=5, fontsize=7, frameon=False)
    fig.tight_layout(rect=(0, 0, 1, 0.86))
    out = a.out or str(Path(a.run) / "fig_timeline.pdf")
    fig.savefig(out)
    fig.savefig(Path(out).with_suffix(".png"), dpi=200)
    print("figura:", out)


if __name__ == "__main__":
    main()
