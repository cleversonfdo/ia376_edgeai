"""Referência rápida em scikit-learn (mesma arquitetura do modelo Keras).

Serve para escolher entradas e tamanho da rede sem TensorFlow e como
comparação float64 do resultado int8.

    python -m ml.train_sklearn --data data/dataset_sint.npz [--real data/dataset_mfd.npz]
"""
import argparse
import json

import numpy as np
from sklearn.neural_network import MLPClassifier

from .common import CLASSES, HIDDEN, INPUTS, load, report, select, standardize_fit


def zscore_baseline(d, n_base=20, z_lim=3.0):
    """Detector do Nível 1 (sem modelo) nos mesmos dados de teste.

    Para cada máquina de teste: linha de base com as primeiras n_base janelas
    normais, depois z máximo por janela (sem EMA nem persistência, porque as
    janelas do dataset são independentes). Só detecta (falha x normal).
    """
    from sim.detector import MON_IDX
    X, y, seeds = d["X_test"], d["y_test"], d["meta_test"][:, 0]
    yt, yp = [], []
    for s in np.unique(seeds):
        m = seeds == s
        Xs, ys = X[m], y[m]
        base = np.flatnonzero(ys == 0)[:n_base]
        mu = Xs[base][:, MON_IDX].mean(0)
        sd = np.maximum(Xs[base][:, MON_IDX].std(0, ddof=1), 0.02 * np.abs(mu) + 1e-6)
        rest = np.setdiff1d(np.arange(len(ys)), base)
        z = np.abs((Xs[rest][:, MON_IDX] - mu) / sd).max(1)
        yt += list(ys[rest] != 0)
        yp += list(z > z_lim)
    yt, yp = np.array(yt), np.array(yp)
    tp, fp, fn = (yt & yp).sum(), (~yt & yp).sum(), (yt & ~yp).sum()
    p, r = tp / (tp + fp), tp / (tp + fn)
    f1 = 2 * p * r / (p + r)
    print(f"\n== z-score (Nível 1, sem modelo) ==  detecção: P {p:.3f} R {r:.3f} F1 {f1:.3f}"
          f"  (FP {fp} em {(~yt).sum()} normais)")
    return {"det_precision": float(p), "det_recall": float(r), "det_f1": float(f1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--real", default=None, help="dataset do MaFaulDa para teste fora do domínio")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    d = load(a.data)
    Xtr, ytr = select(d["X_train"]), d["y_train"]
    Xte, yte = select(d["X_test"]), d["y_test"]
    mu, sd = standardize_fit(Xtr)
    clf = MLPClassifier(HIDDEN, activation="relu", alpha=1e-3, max_iter=600,
                        early_stopping=True, random_state=0)
    clf.fit((Xtr - mu) / sd, ytr)
    n_par = sum(w.size for w in clf.coefs_) + sum(b.size for b in clf.intercepts_)
    print(f"entradas {len(INPUTS)}  camadas {HIDDEN}  parâmetros {n_par}")
    res = {"train": report(ytr, clf.predict((Xtr - mu) / sd), "treino (máquinas 100-115)"),
           "test": report(yte, clf.predict((Xte - mu) / sd), "teste (máquinas 200-205, nunca vistas)")}

    # recall por faixa de severidade (teste)
    sev = d["meta_test"][:, 2]
    pred = clf.predict((Xte - mu) / sd)
    print("\nrevocação da detecção por severidade (teste):")
    for lo, hi in ((0.1, 0.2), (0.2, 0.4), (0.4, 0.8)):
        m = (yte != 0) & (sev >= lo) & (sev < hi + 1e-9)
        if m.any():
            print(f"  {lo:.1f}-{hi:.1f}: {np.mean(pred[m] != 0):.3f}  (n={m.sum()})")
    ext = (yte == 0) & (d["meta_test"][:, 3] > 0)
    if ext.any():
        print(f"normal com vibração externa classificado como normal: {np.mean(pred[ext] == 0):.3f} (n={ext.sum()})")

    res["zscore"] = zscore_baseline(d)

    if a.real:
        r = load(a.real)
        res["real"] = report(r["y"], clf.predict((select(r["X"]) - mu) / sd),
                             "MaFaulDa (treinado só com sintético)")
    if a.out:
        json.dump(res, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
