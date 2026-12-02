"""Gera o dataset de treino a partir do gerador sintético (e, opcionalmente, do MaFaulDa).

Cada amostra = vetor de 31 features de uma janela de 2 s, calculado pelo MESMO
extrator do nó (sim/features.py, idêntico ao firmware). Assim o modelo vê no
treino exatamente o que verá no ESP32.

Aleatorização de domínio (para não decorar o gerador):
  - várias "unidades" de máquina (sementes) com assinaturas saudáveis diferentes
  - carga 0,2..1,0; severidade das falhas 0,1..0,8
  - parte das janelas normais com vibração externa pela base
Separação por máquina: as sementes de teste nunca aparecem no treino.

    python -m ml.make_dataset --out data/dataset_sint.npz --per-class 600
    python -m ml.make_dataset --out data/dataset_mfd.npz --mafaulda dataset --per-class 200
"""
from __future__ import annotations

import argparse
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from sim import features as F
from sim.signal_model import MachineModel, MachineState

CLASSES = ("normal", "unbalance", "misalignment", "looseness")
TRAIN_SEEDS = tuple(range(100, 116))     # 16 unidades no treino
TEST_SEEDS = tuple(range(200, 206))      # 6 unidades só no teste


def _synthetic_job(args):
    seed, cls, n, rs = args
    rng = np.random.default_rng(rs)
    m = MachineModel(f"u{seed}", seed=seed)
    m.rng = np.random.default_rng(rs + 1)
    X, meta = [], []
    for _ in range(n):
        st = MachineState(load=float(rng.uniform(0.2, 1.0)))
        sev = 0.0
        if cls == "normal":
            if rng.random() < 0.2:
                st.ext_vib = float(rng.uniform(0.5, 2.5))
        else:
            sev = float(rng.uniform(0.1, 0.8))
            st.faults[cls] = sev
        f = F.extract(m.window(st))
        X.append(F.to_vector(f))
        meta.append((seed, st.load, sev, st.ext_vib))
    return X, meta


def synthetic(per_class: int, seeds, base_seed: int, workers: int):
    jobs = []
    per_seed = max(1, per_class // len(seeds))
    for ci, cls in enumerate(CLASSES):
        for si, s in enumerate(seeds):
            jobs.append((s, cls, per_seed, base_seed + 1000 * ci + si))
    X, y, meta = [], [], []
    with ProcessPoolExecutor(workers) as ex:
        for (s, cls, _, _), (xs, ms) in zip(jobs, ex.map(_synthetic_job, jobs)):
            X += xs
            meta += ms
            y += [CLASSES.index(cls)] * len(xs)
    return np.array(X, np.float32), np.array(y, np.int64), np.array(meta, np.float32)


def mafaulda(root: str, per_class: int, seed: int = 0):
    from sim.sources import MaFaulDaSource
    src = MaFaulDaSource(root, "mfd", seed)
    plan = {"normal": [("normal", None)],
            "unbalance": [("imbalance", None)],
            "misalignment": [("horizontal-misalignment", None), ("vertical-misalignment", None)]}
    X, y, meta = [], [], []
    for cls, sources in plan.items():
        for i in range(per_class):
            mclass, level = sources[i % len(sources)]
            w, info = src.window(MachineState(load=0.5), {"class": mclass, "level": level,
                                                          "fr_range": [25, 35]})
            X.append(F.to_vector(F.extract(w)))
            y.append(CLASSES.index(cls))
            meta.append((-1, 0.5, info["severity"], 0.0))
    return np.array(X, np.float32), np.array(y, np.int64), np.array(meta, np.float32)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-class", type=int, default=600)
    ap.add_argument("--mafaulda", default=None, help="raiz do MaFaulDa (gera dataset real)")
    ap.add_argument("--workers", type=int, default=os.cpu_count())
    a = ap.parse_args()
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    if a.mafaulda:
        X, y, meta = mafaulda(a.mafaulda, a.per_class)
        np.savez_compressed(a.out, X=X, y=y, meta=meta, names=np.array(F.FEATURE_NAMES),
                            classes=np.array(CLASSES), source="mafaulda")
    else:
        Xtr, ytr, mtr = synthetic(a.per_class, TRAIN_SEEDS, 1, a.workers)
        Xte, yte, mte = synthetic(max(a.per_class // 3, len(TEST_SEEDS)), TEST_SEEDS, 9, a.workers)
        np.savez_compressed(a.out, X_train=Xtr, y_train=ytr, meta_train=mtr,
                            X_test=Xte, y_test=yte, meta_test=mte,
                            names=np.array(F.FEATURE_NAMES), classes=np.array(CLASSES),
                            source="synthetic")
        print(f"treino {Xtr.shape}  teste {Xte.shape}")
    print("salvo em", a.out)


if __name__ == "__main__":
    main()
