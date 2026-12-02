"""Dataset do classificador TinyML com entrada z (desvio da linha de base da máquina).

Duas fontes, sempre convertidas para o MESMO espaço de entrada (ml/zfeat.py):

1. Sintético (sim/signal_model.py): 16 máquinas de treino e 6 de teste; para
   cada máquina, 20 janelas normais extras formam a linha de base (como o nó
   faz) e todas as janelas do dataset viram vetores z. Traz as 4 classes (inclui folga).
2. MaFaulDa (opcional, --mafaulda): só arquivos com rotação FORA de --hold
   (padrão 25–35 Hz). Essa faixa é a do cenário `mafaulda_replay`, então as
   rodadas nas placas ficam como teste independente (sem vazamento de arquivo).
   A linha de base de cada janela vem de janelas normais de OUTROS arquivos
   com rotação próxima (±2,5 Hz): é o "normal" que a máquina aprenderia
   operando naquela rotação. 20 % dos arquivos (sorteio por arquivo) ficam
   para validação.

    python -m ml.make_dataset_z --out data/dataset_z.npz --mafaulda dataset
    python -m ml.make_dataset_z --out data/dataset_z_sint.npz          # só sintético

Na primeira vez a rotação de cada arquivo do MaFaulDa é medida pelo tacômetro
(lê o CSV inteiro) e guardada em dataset/index.json: leva alguns minutos.
"""
from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from sim import features as F
from sim.signal_model import MachineState

from . import zfeat as Z
from .make_dataset import CLASSES, TEST_SEEDS, TRAIN_SEEDS, _synthetic_job, synthetic

FAULT_OF = {"normal": "normal", "imbalance": "unbalance",
            "horizontal-misalignment": "misalignment", "vertical-misalignment": "misalignment"}


# ----------------------------------------------------------------- sintético
def synthetic_z(per_class: int, workers: int, rng: np.random.Generator):
    out = {}
    for split, seeds, base_seed, n in (("train", TRAIN_SEEDS, 1, per_class),
                                       ("test", TEST_SEEDS, 9, max(per_class // 3, len(TEST_SEEDS)))):
        X, y, meta = synthetic(n, seeds, base_seed, workers)
        # linha de base de cada máquina: 20 janelas normais extras (não entram no dataset)
        jobs = [(s, "normal", Z.N_BASE, 777_000 + base_seed * 1000 + i) for i, s in enumerate(seeds)]
        with ProcessPoolExecutor(workers) as ex:
            bases = dict(zip(seeds, ex.map(_synthetic_job, jobs)))
        Zs, ys = [], []
        for s in seeds:
            idx = np.flatnonzero(meta[:, 0] == s)
            mu, sd = Z.baseline(np.array(bases[s][0], np.float32))
            Zs.append(Z.zvec(X[idx], mu, sd))
            ys.append(y[idx])
        out[split] = (np.vstack(Zs), np.concatenate(ys))
        print(f"sintético {split}: {len(out[split][1])} janelas")
    return out


# ------------------------------------------------------------------ MaFaulDa
def _fr_job(args):
    root, entry = args
    from sim.sources import MaFaulDaSource
    src = MaFaulDaSource(root, "mfd", 0)
    return entry["file"], src.file_fr(dict(entry))


def _win_job(args):
    root, entry, k, seed = args
    from sim.sources import MaFaulDaSource
    src = MaFaulDaSource(root, "mfd", seed)
    X = []
    for _ in range(k):
        w, _info = src.window_from(entry, MachineState(load=0.5))
        X.append(F.to_vector(F.extract(w)))
    return entry["file"], np.array(X, np.float32)


def mafaulda_z(root: str, hold, per_file: dict, workers: int, rng: np.random.Generator,
               val_frac: float = 0.2, band_hz: float = 2.5):
    idx_path = Path(root) / "index.json"
    from sim.sources import MaFaulDaSource
    index = MaFaulDaSource(root, "mfd", 0).index          # cria index.json se faltar

    # 1) rotação de todos os arquivos (cache em index.json)
    todo = [e for e in index if "fr_hz" not in e]
    if todo:
        print(f"medindo a rotação de {len(todo)} arquivos (uma vez só)...", flush=True)
        fr = {}
        with ProcessPoolExecutor(workers) as ex:
            for i, (f, v) in enumerate(ex.map(_fr_job, [(root, e) for e in todo], chunksize=4)):
                fr[f] = v
                if (i + 1) % 50 == 0:
                    print(f"  {i + 1}/{len(todo)}", flush=True)
        for e in index:
            if e["file"] in fr:
                e["fr_hz"] = fr[e["file"]]
        idx_path.write_text(json.dumps(index, indent=1))

    # 2) arquivos fora da faixa reservada; sorteio treino/validação por arquivo
    use = [e for e in index if e["class"] in FAULT_OF and e.get("fr_hz", 0) > 5
           and not (hold[0] <= e["fr_hz"] <= hold[1])]
    print(f"MaFaulDa: {len(use)} arquivos fora de {hold[0]}–{hold[1]} Hz "
          f"({sum(e['class'] == 'normal' for e in use)} normais)")

    # 3) janelas e features (paralelo por arquivo)
    jobs = [(root, e, per_file[FAULT_OF[e["class"]]], int(rng.integers(1 << 30))) for e in use]
    feats = {}
    with ProcessPoolExecutor(workers) as ex:
        for i, (f, X) in enumerate(ex.map(_win_job, jobs, chunksize=2)):
            feats[f] = X
            if (i + 1) % 50 == 0:
                print(f"  janelas: {i + 1}/{len(jobs)} arquivos", flush=True)

    # 4) z de cada janela contra janelas normais de OUTROS arquivos com rotação próxima
    normals = [e for e in use if e["class"] == "normal"]
    Zs, ys, split, frs = [], [], [], []
    val_files = {e["file"] for e in use if rng.random() < val_frac}
    skipped = 0
    for e in use:
        near = [n for n in normals if n["file"] != e["file"] and abs(n["fr_hz"] - e["fr_hz"]) <= band_hz]
        if not near:
            skipped += 1
            continue
        pool = np.vstack([feats[n["file"]] for n in near])
        base = pool[rng.permutation(len(pool))[:Z.N_BASE]]
        mu, sd = Z.baseline(base)
        Xf = feats[e["file"]]
        Zs.append(Z.zvec(Xf, mu, sd))
        ys += [CLASSES.index(FAULT_OF[e["class"]])] * len(Xf)
        split += [e["file"] in val_files] * len(Xf)
        frs += [e["fr_hz"]] * len(Xf)
    if skipped:
        print(f"  {skipped} arquivos sem normal vizinho (±{band_hz} Hz) ignorados")
    Zm, ym, vm = np.vstack(Zs), np.array(ys, np.int64), np.array(split)
    print(f"MaFaulDa: treino {np.sum(~vm)} / validação {np.sum(vm)} janelas; "
          f"por classe: {np.bincount(ym, minlength=len(CLASSES)).tolist()}")
    return {"train": (Zm[~vm], ym[~vm]), "val": (Zm[vm], ym[vm]), "fr": np.array(frs)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-class", type=int, default=600, help="janelas sintéticas por classe (treino)")
    ap.add_argument("--mafaulda", default=None, help="raiz do MaFaulDa")
    ap.add_argument("--hold", type=float, nargs=2, default=(25.0, 35.0),
                    help="faixa de rotação reservada para o teste nas placas (Hz)")
    ap.add_argument("--workers", type=int, default=os.cpu_count())
    a = ap.parse_args()
    rng = np.random.default_rng(0)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)

    syn = synthetic_z(a.per_class, a.workers, rng)
    Ztr, ytr = syn["train"]
    src_tr = np.zeros(len(ytr), np.int8)
    save = {"Z_test_sint": syn["test"][0], "y_test_sint": syn["test"][1]}
    if a.mafaulda:
        # janelas por arquivo: equilibra as classes (há ~10x mais arquivos de falha que normais)
        mfd = mafaulda_z(a.mafaulda, a.hold, {"normal": 10, "unbalance": 2, "misalignment": 1},
                         a.workers, rng)
        Ztr = np.vstack([Ztr, mfd["train"][0]])
        ytr = np.concatenate([ytr, mfd["train"][1]])
        src_tr = np.concatenate([src_tr, np.ones(len(mfd["train"][1]), np.int8)])
        save.update(Z_val_mfd=mfd["val"][0], y_val_mfd=mfd["val"][1])
    np.savez_compressed(a.out, Z_train=Ztr, y_train=ytr, src_train=src_tr,
                        monitored=np.array(Z.MONITORED), inputs=np.array(Z.INPUTS),
                        classes=np.array(CLASSES), input="zlog", hold=np.array(a.hold), **save)
    print("salvo em", a.out, "| treino:", np.bincount(ytr, minlength=len(CLASSES)).tolist())


if __name__ == "__main__":
    main()
