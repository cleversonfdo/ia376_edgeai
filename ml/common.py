"""Definições compartilhadas pelo treino (Keras e scikit-learn)."""
import numpy as np

from sim.features import FEATURE_NAMES

CLASSES = ("normal", "unbalance", "misalignment", "looseness")

# Entradas do modelo: tudo menos as grandezas de CONTEXTO (rotação, frequência
# e corrente dependem da carga, não da falha) e a banda lateral de barra
# quebrada (instável com a carga; ver sim/detector.py).
EXCLUDE = ("fr_hz", "fe_hz", "i_rms", "bb_sb_db")
INPUTS = tuple(n for n in FEATURE_NAMES if n not in EXCLUDE)
IN_IDX = np.array([FEATURE_NAMES.index(n) for n in INPUTS])

HIDDEN = (32, 16)      # MLP pequeno: ~1,6 k parâmetros, poucos kB em int8


def load(path):
    d = np.load(path, allow_pickle=False)
    return {k: d[k] for k in d.files}


def standardize_fit(X):
    mu = X.mean(axis=0)
    sd = X.std(axis=0)
    sd[sd < 1e-6] = 1.0
    return mu.astype(np.float32), sd.astype(np.float32)


def select(X):
    return X[:, IN_IDX]


def report(y_true, y_pred, title=""):
    from sklearn.metrics import accuracy_score, confusion_matrix, f1_score
    acc = accuracy_score(y_true, y_pred)
    f1 = f1_score(y_true, y_pred, average="macro")
    cm = confusion_matrix(y_true, y_pred, labels=range(len(CLASSES)))
    yb, pb = y_true != 0, y_pred != 0          # detecção binária: falha x normal
    tp, fp, fn = int((yb & pb).sum()), int((~yb & pb).sum()), int((yb & ~pb).sum())
    p = tp / (tp + fp) if tp + fp else float("nan")
    r = tp / (tp + fn) if tp + fn else float("nan")
    f1b = 2 * p * r / (p + r) if tp else 0.0
    print(f"\n== {title} ==  acurácia {acc:.3f}  F1 macro {f1:.3f}  |  detecção: P {p:.3f} R {r:.3f} F1 {f1b:.3f}")
    print("matriz de confusão (linhas = real):", ", ".join(CLASSES))
    for c, row in zip(CLASSES, cm):
        print(f"  {c:13s}", " ".join(f"{v:5d}" for v in row))
    return {"accuracy": float(acc), "f1_macro": float(f1), "det_precision": p, "det_recall": r,
            "det_f1": f1b, "confusion": cm.tolist()}
