"""Avaliação de uma rodada: cruza o gabarito (truth.csv) com as saídas dos nós.

    python -m sim.evaluate --run runs/demo_YYYYmmdd_HHMMSS --node m1=m1.csv --node m2=m2.csv

As saídas dos nós podem vir do log do nó virtual ou de um export do InfluxDB
com as mesmas colunas (win_id, state, nbytes, ...).

Métricas:
  - por janela: precisão, revocação e F1 de "alarme" contra "falha no gabarito"
    (janelas de aprendizado e com motor parado ficam de fora)
  - eventos de falso alarme (entradas em alarme com gabarito normal) e taxa por dia
  - atraso de detecção por episódio de falha (tempo de roteiro)
  - regra de frota reproduzida offline: veredito durante causa comum x falha real
  - banda: bytes enviados por dia x envio do sinal bruto
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C

FAULT_LABELS = ("unbalance", "misalignment", "looseness", "broken_bar", "bearing")  # bearing: injeção ao vivo (fora das classes do modelo)
RAW_BPS = (3 * C.FS_VIB + C.FS_CUR + C.FS_AUD) * 2   # bytes/s do sinal bruto (int16)


def per_machine(truth: pd.DataFrame, node: pd.DataFrame) -> tuple[dict, pd.DataFrame]:
    d = truth.merge(node, on="win_id", how="inner")
    d = d.sort_values("t_rel_s")
    ev = d[(d.state >= 2)]                       # exclui parado e aprendendo
    y = ev.label.isin(FAULT_LABELS)
    yhat = ev.state == 4
    tp, fp = int((y & yhat).sum()), int((~y & yhat).sum())
    fn, tn = int((y & ~yhat).sum()), int((~y & ~yhat).sum())
    prec = tp / (tp + fp) if tp + fp else float("nan")
    rec = tp / (tp + fn) if tp + fn else float("nan")
    f1 = 2 * prec * rec / (prec + rec) if tp else (0.0 if (fp or fn) else float("nan"))

    # eventos de falso alarme: entrada em alarme com gabarito normal
    alarm = (d.state == 4).astype(int)
    starts = d[(alarm.diff() == 1) & ~d.label.isin(FAULT_LABELS) & (d.state == 4)]
    normal_time = ev[~y].shape[0]
    span = d.t_rel_s.max() - d.t_rel_s.min()
    cycle = span / max(1, len(d) - 1)
    fa_per_day = len(starts) / max(1e-9, normal_time * cycle) * 86400

    # atraso por episódio (tempo de roteiro)
    delays = []
    lab = d.label.isin(FAULT_LABELS).astype(int)
    ep_id = (lab.diff() == 1).cumsum()
    for _, g in d[lab == 1].groupby(ep_id[lab == 1]):
        hit = g[g.state == 4]
        delays.append({"label": g.label.iloc[0], "t0": float(g.t_rel_s.iloc[0]),
                       "delay_s": float(hit.t_rel_s.iloc[0] - g.t_rel_s.iloc[0]) if len(hit) else None})

    bytes_day = node.nbytes.sum() / max(1e-9, span) * 86400
    res = {"windows": int(len(d)), "evaluated": int(len(ev)), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
           "precision": prec, "recall": rec, "f1": f1, "false_alarm_events": int(len(starts)),
           "false_alarms_per_day": fa_per_day, "episodes": delays,
           "bytes_per_day": bytes_day, "raw_bytes_per_day": RAW_BPS * 86400 * (C.WINDOW_S / cycle) if cycle else None,
           "raw_bytes_per_day_continuous": RAW_BPS * 86400,
           "t_feat_us_median": float(node.t_feat_us.median()) if "t_feat_us" in node else None}
    return res, d


def fleet_offline(frames: dict, window_s: float) -> pd.DataFrame:
    """Reproduz a regra do fog_service sobre o tempo de roteiro."""
    rows = []
    for m, d in frames.items():
        for r in d.itertuples():
            rows.append((r.t_rel_s, m, r.state, r.label, r.ext_vib))
    ev = pd.DataFrame(rows, columns=["t", "m", "state", "label", "ext_vib"]).sort_values("t")
    latest, out = {}, []
    for r in ev.itertuples():
        latest[r.m] = r
        peers = [p for k, p in latest.items() if k != r.m and r.t - p.t <= window_s and p.state != 0]
        if r.state not in (3, 4):
            v = "ok"
        elif any(p.state in (3, 4) for p in peers):
            v = "causa_comum"
        elif not peers:
            v = "suspeita_isolada"
        else:
            v = "falha_confirmada" if r.state == 4 else "suspeita_isolada"
        ctx = "falha" if r.label in FAULT_LABELS else ("externo" if r.ext_vib > 0 else "normal")
        out.append({"t": r.t, "m": r.m, "verdict": v, "ctx": ctx})
    return pd.DataFrame(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--node", action="append", required=True, help="m1=arquivo.csv")
    ap.add_argument("--fleet-window", type=float, default=15.0, help="em tempo de roteiro (s)")
    a = ap.parse_args()
    truth = pd.read_csv(Path(a.run) / "truth.csv")
    report, frames = {}, {}
    for spec in a.node:
        m, _, f = spec.partition("=")
        res, d = per_machine(truth[truth.machine == m], pd.read_csv(f))
        report[m], frames[m] = res, d
        print(f"\n== {m} ==")
        print(f"janelas avaliadas {res['evaluated']}  TP {res['tp']} FP {res['fp']} FN {res['fn']} TN {res['tn']}")
        print(f"precisão {res['precision']:.3f}  revocação {res['recall']:.3f}  F1 {res['f1']:.3f}")
        print(f"eventos de falso alarme {res['false_alarm_events']}  (~{res['false_alarms_per_day']:.1f}/dia)")
        for e in res["episodes"]:
            print(f"  episódio {e['label']:13s} t0={e['t0']:7.1f}s  atraso={e['delay_s']}")
        print(f"bytes/dia {res['bytes_per_day']/1e3:.1f} kB  (bruto contínuo: {res['raw_bytes_per_day_continuous']/1e9:.2f} GB)")
    fl = fleet_offline(frames, a.fleet_window)
    tab = pd.crosstab(fl.ctx, fl.verdict)
    print("\n== frota (contexto do gabarito x veredito) ==\n", tab)
    report["fleet"] = tab.to_dict()
    # nível de sistema: só conta como alarme o que o fog confirma
    conf = fl.verdict == "falha_confirmada"
    real = fl.ctx == "falha"
    sys_tp, sys_fp, sys_fn = int((conf & real).sum()), int((conf & ~real).sum()), int((~conf & real).sum())
    p = sys_tp / (sys_tp + sys_fp) if sys_tp + sys_fp else float("nan")
    r = sys_tp / (sys_tp + sys_fn) if sys_tp + sys_fn else float("nan")
    f1 = 2 * p * r / (p + r) if sys_tp else 0.0
    print(f"\nsistema (alarme = falha confirmada pelo fog): precisão {p:.3f} revocação {r:.3f} F1 {f1:.3f}"
          f"  (FP {sys_fp})")
    report["system"] = {"tp": sys_tp, "fp": sys_fp, "fn": sys_fn, "precision": p, "recall": r, "f1": f1}
    out = Path(a.run) / "report.json"
    out.write_text(json.dumps(report, indent=1, default=str, ensure_ascii=False))
    print("\nrelatório:", out)


if __name__ == "__main__":
    main()
