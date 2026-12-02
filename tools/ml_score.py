"""Acerto do classificador TinyML publicado pelas placas numa rodada.

Compara ml_class (node_m*.csv, exportado do InfluxDB) com o gabarito da rodada
(truth.csv), nas janelas avaliáveis (linha de base pronta, motor ligado).

    python -m tools.ml_score runs/<rodada>
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

CLASSES = ["normal", "unbalance", "misalignment", "looseness"]


def main():
    run = Path(sys.argv[1])
    truth = pd.read_csv(run / "truth.csv")
    rows = []
    for node in sorted(run.glob("node_m*.csv")):
        m = node.stem.split("_")[1]
        cols = ["win_id", "label"] + (["ext_vib"] if "ext_vib" in truth else [])
        t = truth[truth.machine == m].drop_duplicates("win_id", keep="last")[cols]
        d = pd.read_csv(node).merge(t, on="win_id")
        if "ml_class" not in d:
            print(f"{m}: sem ml_class (firmware sem modelo?)")
            continue
        d = d[(d.state >= 2) & (d.ml_class != 255)]
        out = d[d.label == "bearing"]             # rolamento (injeção ao vivo): fora das 4 classes
        if len(out):
            vc = out.ml_class.astype(int).map(lambda i: CLASSES[i] if i < len(CLASSES) else str(i)).value_counts()
            print(f"{m}: {len(out)} janelas de rolamento (fora das classes do modelo) publicadas como "
                  + ", ".join(f"{k} {v}" for k, v in vc.items()) + " — não entram no acerto")
        d = d[d.label.isin(CLASSES)]
        rows.append(d.assign(machine=m))
        if "t_infer_us" in d and d.t_infer_us.notna().any():
            print(f"{m}: {len(d)} janelas com classe; inferência mediana {d.t_infer_us.median() / 1000:.2f} ms")
    if not rows:
        print("nenhuma janela com classe do modelo")
        return
    d = pd.concat(rows, ignore_index=True)
    if "ext_vib" not in d:
        d["ext_vib"] = 0.0

    def show(g, title):
        y = g.label.map(CLASSES.index).to_numpy()
        p = g.ml_class.astype(int).to_numpy()
        print(f"\n{title}: {np.mean(y == p) * 100:.1f} % de acerto ({int(np.sum(y == p))}/{len(y)})")
        print("matriz de confusão (linhas = real, colunas = classe publicada):")
        print(pd.crosstab(pd.Series([CLASSES[i] for i in y], name="real"),
                          pd.Series([CLASSES[i] if i < len(CLASSES) else str(i) for i in p], name="placa")).to_string())

    show(d, "TinyML nas placas")
    ext = d.ext_vib > 0
    if ext.any():
        # vibração externa pela base (causa comum): para o nó, sozinho, ela se parece
        # com uma falha (ex.: desbalanceamento); quem separa é a regra de frota do fog
        show(d[~ext], "TinyML sem as janelas de vibração externa")
        print(f"\n{int(ext.sum())} janelas com vibração externa: em parte delas o nó acusa e classifica como falha; "
              "o fog as marca como causa comum (ver 'frota' na avaliação).")


if __name__ == "__main__":
    main()
