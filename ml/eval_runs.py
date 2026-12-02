"""Testa o classificador nas rodadas reais das placas (runs/<rodada>/node_m*.csv).

Reconstrói a entrada z exatamente como o nó: a linha de base é feita com as
janelas em que o detector estava APRENDENDO (estado 1), e o modelo só é
avaliado nas janelas seguintes com o motor ligado (estado >= 2).

    # modelo TFLite (no contêiner trainer ou com tensorflow instalado)
    python -m ml.eval_runs --tflite ml/out/model_int8.tflite --data data/dataset_z.npz runs/mafaulda_replay_*/
    # referência scikit-learn (sem TensorFlow): treina na hora com o mesmo dataset
    python -m ml.eval_runs --sklearn --data data/dataset_z.npz runs/mafaulda_replay_*/
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from sim.features import FEATURE_NAMES

from . import zfeat as Z
from .common import CLASSES, report, standardize_fit

LABEL = {"normal": 0, "unbalance": 1, "misalignment": 2, "looseness": 3}


def run_inputs(run: Path):
    """(entrada do modelo, rótulo, máquina) de todas as janelas avaliáveis da rodada."""
    truth = pd.read_csv(run / "truth.csv")
    Xs, ys, ms = [], [], []
    for node in sorted(run.glob("node_m*.csv")):
        m = node.stem.split("_")[1]
        t = truth[truth.machine == m].drop_duplicates("win_id", keep="last")[["win_id", "label"]]
        d = pd.read_csv(node).merge(t, on="win_id").sort_values("win_id")
        X = d[list(FEATURE_NAMES)].to_numpy(np.float32)
        base = d.state.to_numpy() == 1
        if base.sum() < 2:
            continue
        mu, sd = Z.baseline(X[base])
        ev = (d.state.to_numpy() >= 2) & d.label.isin(LABEL).to_numpy()
        Xs.append(Z.transform(Z.zvec(X[ev], mu, sd)))
        ys.append(d.label[ev].map(LABEL).to_numpy())
        ms += [m] * int(ev.sum())
    return np.vstack(Xs), np.concatenate(ys), np.array(ms)


def tflite_predict(path: str, X: np.ndarray) -> np.ndarray:
    import tensorflow as tf
    it = tf.lite.Interpreter(model_path=path)
    it.allocate_tensors()
    di, do = it.get_input_details()[0], it.get_output_details()[0]
    out = []
    for x in X:
        x = x[None, :].astype(np.float32)
        if di["dtype"] == np.int8:
            s, zp = di["quantization"]
            x = np.clip(np.round(x / s + zp), -128, 127).astype(np.int8)
        it.set_tensor(di["index"], x)
        it.invoke()
        out.append(int(np.argmax(it.get_tensor(do["index"])[0])))
    return np.array(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--data", required=True, help="dataset z usado no treino (padronização)")
    ap.add_argument("--tflite", default=None)
    ap.add_argument("--sklearn", action="store_true")
    a = ap.parse_args()
    d = np.load(a.data)
    Xtr, ytr = Z.transform(d["Z_train"]), d["y_train"]
    mu, sd = standardize_fit(Xtr)
    if a.sklearn:
        from sklearn.neural_network import MLPClassifier
        from .common import HIDDEN
        clf = MLPClassifier(HIDDEN, activation="relu", alpha=1e-3, max_iter=800,
                            early_stopping=True, random_state=0).fit((Xtr - mu) / sd, ytr)
        predict = lambda X: clf.predict((X - mu) / sd)          # noqa: E731
    else:
        predict = lambda X: tflite_predict(a.tflite, (X - mu) / sd)  # noqa: E731
    allX, ally = [], []
    for r in a.runs:
        X, y, m = run_inputs(Path(r))
        p = predict(X)
        report(y, p, f"{Path(r).name}")
        allX.append(p); ally.append(y)
    if len(a.runs) > 1:
        report(np.concatenate(ally), np.concatenate(allX), "todas as rodadas")


if __name__ == "__main__":
    main()
