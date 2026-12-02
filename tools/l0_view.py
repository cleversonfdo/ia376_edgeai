"""Visualização ao vivo do L0: o que o feeder está gerando e enviando às placas.

Lê <rodada>/tap/<máquina>.npz, gravado pelo feeder com --tap (a última janela
de cada máquina), e desenha, para cada máquina:

  1. tempo: trecho de 60 ms (~2 voltas) do sinal radial — original do MaFaulDa
     a 50 kHz (linha cinza), reamostrado a 3,2 kHz (pontos) e o que foi enviado
     à placa (com o ruído e a quantização do ADXL345 emulado);
  2. espectro: original x reamostrado, com o limite de Nyquist da placa
     (1,6 kHz) e as harmônicas da rotação (1X, 2X, 3X);
  3. o que foi enviado: contagens int16 dos 3 eixos (0,25 s).

Na máquina sintética (M1 no cenário demo) não existe sinal "original": o
gerador já produz a 3,2 kHz, e só o sinal gerado/enviado aparece.

    python -m tools.l0_view                 # janela do matplotlib; confere a cada 15 s (leve)
    python -m tools.l0_view --once out.png  # uma imagem (teste)
No notebook: notebooks/l0_ao_vivo.ipynb.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
FS_VIB = 3200
LSB_G = 0.0039
COLORS = {"m1": "#2f6f9f", "m2": "#c0592b"}


def latest_run(runs: Path = ROOT / "runs") -> Path | None:
    """Rodada mais recente que tem espelho (tap/)."""
    cands = [p.parent for p in runs.glob("*/tap") if p.is_dir()]
    return max(cands, key=lambda p: p.stat().st_mtime) if cands else None


def load(run: Path, mid: str) -> dict | None:
    f = run / "tap" / f"{mid}.npz"
    if not f.exists():
        return None
    try:
        with np.load(f) as z:
            d = {k: z[k] for k in z.files if k != "meta"}
            d.update(json.loads(str(z["meta"])))
        d["_age_s"] = time.time() - f.stat().st_mtime
        return d
    except Exception:          # arquivo sendo trocado: tenta na próxima atualização
        return None


def _spectrum(x: np.ndarray, fs: float):
    x = x - x.mean()
    w = np.hanning(len(x))
    X = np.abs(np.fft.rfft(x * w)) / (w.sum() / 2)
    return np.fft.rfftfreq(len(x), 1 / fs), X


def _envelope(f: np.ndarray, X: np.ndarray, fmin: float = 5, n: int = 1200):
    """Reduz o espectro a ~n pontos em escala log, guardando o máximo de cada
    faixa (os picos 1X/2X continuam visíveis). Desenhar 50 mil pontos a cada
    atualização pesava na CPU do notebook — e o Pi emulado e o feeder dividem
    essa CPU."""
    k = f >= fmin
    f, X = f[k], X[k]
    if len(f) <= n:
        return f, X
    edges = np.geomspace(f[0], f[-1] * 1.0001, n + 1)
    idx = np.searchsorted(f, edges)
    fo, Xo = [], []
    for a, b in zip(idx[:-1], idx[1:]):
        if b > a:
            j = a + int(np.argmax(X[a:b]))
            fo.append(f[j]); Xo.append(X[j])
    return np.array(fo), np.array(Xo)


def signature(run: Path, machines=("m1", "m2")) -> tuple:
    """Muda quando chega uma janela nova (para não redesenhar à toa)."""
    out = []
    for m in machines:
        f = run / "tap" / f"{m}.npz"
        out.append(f.stat().st_mtime if f.exists() else 0)
    return tuple(out)


def title(d: dict) -> str:
    if d.get("source") == "mafaulda":
        what = f"MaFaulDa {d.get('file', '')}  ·  rotação {d.get('fr_tach_hz', '?')} Hz"
    else:
        f = {k: v for k, v in (d.get("faults") or {}).items() if v}
        what = "sintético  ·  carga {}  ·  {}".format(d.get("load", "?"), f or "sem falha")
    return (f"{d['machine'].upper()}  janela {d['win_id']}  t={d['t_rel_s']:.0f} s  "
            f"[gabarito: {d['label']}]\n{what}  ·  enviados {d['payload_bytes'] / 1024:.0f} kB "
            f"em {d['send_s']:.1f} s  ·  há {d['_age_s']:.0f} s")


def _panel_time(a, d, c, sent_g):
    t_end = 0.060
    m = int(t_end * FS_VIB)
    tm = np.arange(m) / FS_VIB * 1e3
    if "raw_rad_g" in d:
        fs_raw, raw, res = float(d["raw_fs"]), d["raw_rad_g"], d["res_rad_g"]
        n = int(t_end * fs_raw)
        a.plot(np.arange(n) / fs_raw * 1e3, raw[:n] - raw.mean(), color="0.6", lw=0.8,
               label="original 50 kHz")
        a.plot(tm, res[:m] - res.mean(), "o", ms=2.5, color=c, label="reamostrado 3,2 kHz")
        a.plot(tm, sent_g[:m] - sent_g.mean(), lw=0.6, color=c, alpha=0.5,
               label="enviado (+ ruído e quantização)")
    else:
        a.plot(tm, sent_g[:m] - sent_g.mean(), "o-", ms=2.5, lw=0.8, color=c, label="gerado 3,2 kHz")
    a.set_xlabel("ms", fontsize=8)
    a.set_ylabel("radial (g)", fontsize=8)
    a.legend(fontsize=7, loc="upper right")


def _panel_spectrum(a, d, c, sent_g, fr):
    if "raw_rad_g" in d:
        f0, X0 = _spectrum(d["raw_rad_g"].astype(float), float(d["raw_fs"]))
        k = f0 <= 5000
        f0, X0 = _envelope(f0[k], X0[k])
        a.loglog(f0, X0 + 1e-7, color="0.6", lw=0.7, label="original 50 kHz")
        f1, X1 = _spectrum(d["res_rad_g"].astype(float), FS_VIB)
        lab = "reamostrado 3,2 kHz"
    else:
        f1, X1 = _spectrum(sent_g, FS_VIB)
        lab = "gerado 3,2 kHz"
    f1, X1 = _envelope(f1, X1)
    a.loglog(f1, X1 + 1e-7, color=c, lw=0.9, label=lab)
    a.set_xlim(5, 5000)
    top = a.get_ylim()[1]
    a.axvline(FS_VIB / 2, color="k", ls="--", lw=0.8)
    a.text(FS_VIB / 2, top, " Nyquist da\n placa 1,6 kHz", fontsize=7, va="top")
    if fr:
        for h in (1, 2, 3):
            a.axvline(h * fr, color="#7a7a00", lw=0.6, alpha=0.7)
            a.text(h * fr, top, f"{h}X", fontsize=7, va="top", ha="center")
    a.set_xlabel("Hz", fontsize=8)
    a.set_ylabel("amplitude (g)", fontsize=8)
    a.legend(fontsize=7, loc="lower left")


def _panel_sent(a, d, c):
    n = int(0.25 * FS_VIB)
    tt = np.arange(n) / FS_VIB * 1e3
    for i, (lab, cc) in enumerate(zip(("x radial", "y tangencial", "z axial"), (c, "0.35", "#5a9c4b"))):
        v = d["vib"][:n, i].astype(float)
        a.plot(tt, v - v.mean() + 40 * (1 - i), lw=0.6, color=cc, label=lab)
    a.set_xlabel("ms", fontsize=8)
    a.set_ylabel("contagens int16 enviadas\n(média removida, eixos deslocados)", fontsize=7)
    a.legend(fontsize=7, loc="upper right", ncol=3, framealpha=0.8)


def draw(fig, run: Path, machines=("m1", "m2")):
    fig.clf()
    # layout fixo: tight_layout recalculado a cada atualização custava CPU
    axs = fig.subplots(3, len(machines), squeeze=False,
                       gridspec_kw=dict(left=0.07, right=0.99, top=0.89, bottom=0.06,
                                        hspace=0.45, wspace=0.15))
    fig.suptitle(f"L0 ao vivo — {run.name}", fontsize=11)
    for j, mid in enumerate(machines):
        d = load(run, mid)
        col = axs[:, j]
        if d is None:
            col[0].set_title(f"{mid.upper()}: aguardando a primeira janela...")
            for a in col:
                a.set_axis_off()
            continue
        c = COLORS.get(mid, "k")
        col[0].set_title(title(d), fontsize=8, loc="left")
        sent_g = d["vib"][:, 0].astype(float) * LSB_G
        fr = float(d["fr_tach_hz"]) if d.get("fr_tach_hz") not in ("", None) else None
        _panel_time(col[0], d, c, sent_g)
        _panel_spectrum(col[1], d, c, sent_g, fr)
        _panel_sent(col[2], d, c)
        for a in col:
            a.tick_params(labelsize=7)
            a.grid(alpha=0.3)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", default=None, help="pasta da rodada (padrão: a mais recente com tap/)")
    ap.add_argument("--every", type=float, default=15.0, help="intervalo de verificação (s); só redesenha se houver janela nova")
    ap.add_argument("--once", default=None, help="salva uma imagem e sai")
    a = ap.parse_args()
    import matplotlib
    if a.once:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig = plt.figure(figsize=(13, 8))
    run = Path(a.run) if a.run else None
    if a.once:
        draw(fig, run or latest_run())
        fig.savefig(a.once, dpi=110)
        return
    plt.ion()
    last = None
    while plt.fignum_exists(fig.number):
        r = run or latest_run()
        if r is None:
            fig.clf()
            fig.suptitle("nenhuma rodada com espelho ainda: rode o L0 com --tap")
        elif (r, signature(r)) != last:
            draw(fig, r)
            last = (r, signature(r))
        plt.pause(a.every)


if __name__ == "__main__":
    main()
