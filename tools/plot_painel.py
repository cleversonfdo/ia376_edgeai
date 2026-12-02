"""Reconstrói, a partir dos CSV exportados de uma rodada, os painéis principais do
Grafana (estado do nó, veredito da frota, classe do TinyML, velocidade ISO 20816 e z),
com as injeções ao vivo marcadas (injecoes.csv, se existir).

    python -m tools.plot_painel runs/<rodada> [saida.png]
"""
import sys, pandas as pd, numpy as np, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.transforms
from matplotlib.patches import Patch
R = sys.argv[1]; OUT = sys.argv[2] if len(sys.argv) > 2 else f"{R}/fig_painel.png"
t0 = float(open(f"{R}/t0.txt").read().split()[0])
nodes = {}
for m in ("m1", "m2"):
    d = pd.read_csv(f"{R}/node_{m}.csv")
    d["t"] = ((pd.to_datetime(d.t_fog, utc=True, format="ISO8601") - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds() - t0) / 60
    nodes[m] = d
import os
inj = pd.read_csv(f"{R}/injecoes.csv") if os.path.exists(f"{R}/injecoes.csv") else pd.DataFrame(columns=["t_epoch", "falha", "machine"])
inj["t"] = (inj.t_epoch.astype(float) - t0) / 60

INK, INK2, GRID = "#0b0b0b", "#52514e", "#e4e3df"
STATE = {1: ("aprendendo", "#9aa0a6"), 2: ("normal", "#1baf7a"), 3: ("suspeito", "#eda100"), 4: ("alarme", "#e34948")}
VERD = {0: ("ok", "#1baf7a"), 1: ("falha confirmada", "#e34948"), 2: ("causa comum", "#6250d6"), 3: ("suspeita isolada", "#eda100")}
CLS = {0: ("normal", "#d9d8d4"), 1: ("desbalanceamento", "#2a78d6"), 2: ("desalinhamento", "#eb6834"), 3: ("folga", "#e87ba4")}
LBL = {"unbalance": "desbal. 25 g", "misalignment": "desal. 1,0 mm", "bearing": "rolamento", "ext": "vibr. externa", "normal": "normal"}

def lanes(ax, col, cmap, title):
    for i, m in enumerate(("m1", "m2")):
        d = nodes[m].sort_values("t"); tt = d.t.to_numpy(); v = d[col].to_numpy()
        for k in range(len(d) - 1):
            if v[k] in cmap and tt[k + 1] - tt[k] < 0.5:
                ax.barh(1 - i, tt[k + 1] - tt[k], left=tt[k], height=0.75, color=cmap[v[k]][1], linewidth=0)
    ax.set_yticks([1, 0], ["M1", "M2"]); ax.set_ylim(-0.6, 1.6)
    ax.set_title(title, loc="left", fontsize=10, color=INK)
    ax.legend(handles=[Patch(color=c, label=n) for n, c in cmap.values()], loc="upper left",
              bbox_to_anchor=(1.005, 1), fontsize=8, frameon=False)

fig, axs = plt.subplots(5, 1, figsize=(13, 10.5), sharex=True,
                        gridspec_kw={"height_ratios": [1, 1, 1, 1.6, 1.6], "hspace": 0.45})
lanes(axs[0], "state", STATE, "Estado do nó (L1)")
lanes(axs[1], "fleet_verdict", VERD, "Veredito da frota (L2)")
lanes(axs[2], "ml_class", CLS, "Classe publicada pelo TinyML no nó (L1)")

ax = axs[3]
for lo, hi, c, z in ((0, 1.4, "#eef6ee", "A"), (1.4, 2.8, "#f7f6e9", "B"), (2.8, 4.5, "#fbefe2", "C"), (4.5, 12, "#fbe5e4", "D")):
    ax.axhspan(lo, hi, color=c, lw=0); ax.text(1.002, (lo + min(hi, 10)) / 2, f"zona {z}", transform=ax.get_yaxis_transform(), fontsize=7, color=INK2, va="center")
for m, c in (("m1", "#2a78d6"), ("m2", "#eb6834")):
    d = nodes[m][nodes[m].state >= 1]; ax.plot(d.t, d.vel_rms_x, lw=1.4, color=c, label=m.upper())
ax.set_ylim(0, 10); ax.set_ylabel("mm/s", color=INK2)
ax.set_title("Velocidade RMS radial x — zonas ISO 20816", loc="left", fontsize=10, color=INK)
ax.legend(loc="upper left", bbox_to_anchor=(1.03, 1), fontsize=8, frameon=False)

ax = axs[4]
for m, c in (("m1", "#2a78d6"), ("m2", "#eb6834")):
    d = nodes[m][nodes[m].state >= 2]; ax.plot(d.t, d.z_max, lw=1.4, color=c, label=m.upper())
ax.axhline(3, color=INK2, lw=1, ls="--"); ax.text(1.002, 3, "limiar z = 3", transform=ax.get_yaxis_transform(), fontsize=7, color=INK2, va="center")
ax.set_yscale("symlog", linthresh=10); ax.set_ylim(0, 300)
ax.set_title("z máximo (EMA vs. linha de base)", loc="left", fontsize=10, color=INK)
ax.legend(loc="upper left", bbox_to_anchor=(1.03, 1), fontsize=8, frameon=False)
ax.set_xlabel("minutos desde o início da rodada", color=INK2)

for a in axs:
    for r in inj.itertuples():
        a.axvline(r.t, color=INK2, lw=0.8, ls=":")
    a.grid(axis="x", color=GRID, lw=0.6); a.set_axisbelow(True)
    for s in ("top", "right"): a.spines[s].set_visible(False)
    a.tick_params(colors=INK2, labelsize=8)
seen = set()
for r in inj.itertuples():
    key = (round(r.t, 1), r.falha)
    if key in seen: continue
    seen.add(key)
    who = "M1+M2" if r.falha == "ext" else r.machine.upper()
    axs[0].text(r.t, 0.885, f"{LBL[r.falha]}" + ("" if r.falha == "normal" else f" ({who})"), rotation=35, fontsize=7.5,
                color=INK, ha="left", va="bottom", transform=matplotlib.transforms.blended_transform_factory(axs[0].transData, fig.transFigure))
fig.suptitle(f"Rodada {os.path.basename(R.rstrip('/'))}", x=0.07, ha="left", y=0.995, fontsize=13, color=INK)
fig.subplots_adjust(left=0.07, right=0.86, top=0.85, bottom=0.06)
fig.savefig(OUT, dpi=150)
