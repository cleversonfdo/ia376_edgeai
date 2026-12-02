"""Treino do classificador TinyML (L3): Keras -> TFLite (float32 e int8) -> C.

    # no ambiente do Lab 8 (TensorFlow 2.x) ou no contêiner "trainer":
    python -m ml.train --data data/dataset_sint.npz --out ml/out
    # opcional: teste fora do domínio com dados reais
    python -m ml.train --data data/dataset_sint.npz --real data/dataset_mfd.npz --out ml/out
    # entrada z (desvio da linha de base do nó; ver ml/zfeat.py) — modo atual do firmware
    python -m ml.train --data data/dataset_z.npz --out ml/out --runs runs/mafaulda_replay_*/

Saídas em --out:
    model_int8.tflite, model_f32.tflite
    model_data_int8.h, model_data_f32.h   (formato esperado por main/ml_model.cpp)
    metrics.json                          (acurácia/F1 Keras, f32 e int8; tamanhos)
e copia a variante escolhida (--variant, padrão int8) para
firmware/edge_node/main/model_data.h.
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import numpy as np

from .common import CLASSES, HIDDEN, IN_IDX, INPUTS, load, report, select, standardize_fit

FW_HEADER = Path(__file__).resolve().parents[1] / "firmware/edge_node/main/model_data.h"


def build(n_in: int):
    import tensorflow as tf
    m = tf.keras.Sequential([tf.keras.Input(shape=(n_in,))] +
                            [tf.keras.layers.Dense(h, activation="relu") for h in HIDDEN] +
                            [tf.keras.layers.Dense(len(CLASSES), activation="softmax")])
    m.compile(optimizer=tf.keras.optimizers.Adam(1e-3),
              loss="sparse_categorical_crossentropy", metrics=["accuracy"])
    return m


def convert(model, Xrep, int8: bool) -> bytes:
    import tensorflow as tf
    # from_keras_model aborta no TF 2.16 + Keras 3 ("missing attribute 'value'",
    # LLVM ERROR). Contorno: converter uma função concreta com entrada fixa
    # [1, N_IN] — formato estático, que é o que o TFLite Micro espera.
    n_in = int(model.inputs[0].shape[-1])

    @tf.function(input_signature=[tf.TensorSpec([1, n_in], tf.float32)])
    def serve(x):
        return model(x, training=False)

    conv = tf.lite.TFLiteConverter.from_concrete_functions([serve.get_concrete_function()], model)
    if int8:
        def rep():
            for i in range(min(500, len(Xrep))):
                yield [Xrep[i:i + 1].astype(np.float32)]
        conv.optimizations = [tf.lite.Optimize.DEFAULT]
        conv.representative_dataset = rep
        conv.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
        conv.inference_input_type = tf.int8
        conv.inference_output_type = tf.int8
    return conv.convert()


def tflite_predict(blob: bytes, X: np.ndarray) -> np.ndarray:
    import tensorflow as tf
    it = tf.lite.Interpreter(model_content=blob)
    it.allocate_tensors()
    di, do = it.get_input_details()[0], it.get_output_details()[0]
    out = []
    for x in X:
        x = x[None, :].astype(np.float32)
        if di["dtype"] == np.int8:
            s, z = di["quantization"]
            x = np.clip(np.round(x / s + z), -128, 127).astype(np.int8)
        it.set_tensor(di["index"], x)
        it.invoke()
        out.append(int(np.argmax(it.get_tensor(do["index"])[0])))
    return np.array(out)


def write_header(path: Path, blob: bytes, mu, sd, variant: str, arena: int,
                 inputs=INPUTS, in_idx=IN_IDX, input_kind: str = "raw"):
    arr = ", ".join(f"0x{b:02x}" for b in blob)
    idx_doc = ("IN_IDX = posição no vetor z do detector (det::MONITORED); entrada = sinal(z)·ln(1+|z|)"
               if input_kind == "zlog" else "IN_IDX = índice em feat::Idx")
    lines = [
        "// GERADO por ml/train.py — não editar à mão.",
        f"// variante: {variant}; entrada: {input_kind}; {idx_doc}",
        f"// entradas: {', '.join(inputs)}",
        "#pragma once",
        "namespace model {",
        f"alignas(16) const unsigned char data[] = {{{arr}}};",
        f"const unsigned int len = {len(blob)};",
        f"constexpr int N_IN = {len(inputs)};",
        f"constexpr int IN_IDX[N_IN] = {{{', '.join(str(int(i)) for i in in_idx)}}};",
        f"constexpr float MEAN[N_IN] = {{{', '.join(f'{float(v):.8e}f' for v in mu)}}};",
        f"constexpr float STD[N_IN] = {{{', '.join(f'{float(v):.8e}f' for v in sd)}}};",
        f"constexpr int N_CLASSES = {len(CLASSES)};",
        f"constexpr int ARENA_BYTES = {arena};",
        f'constexpr const char* VARIANT = "{variant}";',
        f'constexpr const char* INPUT = "{input_kind}";',
        f"constexpr bool INPUT_ZLOG = {'true' if input_kind == 'zlog' else 'false'};",
        "}  // namespace model",
        "",
    ]
    path.write_text("\n".join(lines))


def main():
    import tensorflow as tf
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--real", default=None)
    ap.add_argument("--out", default="ml/out")
    ap.add_argument("--variant", choices=("int8", "f32"), default="int8",
                    help="qual modelo copiar para o firmware")
    ap.add_argument("--epochs", type=int, default=300)
    ap.add_argument("--arena", type=int, default=10240)
    ap.add_argument("--runs", nargs="*", default=[], help="rodadas das placas para testar (modo z)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    tf.keras.utils.set_random_seed(0)

    d = load(a.data)
    zmode = "input" in d and str(d["input"]) == "zlog"
    if zmode:
        from . import zfeat as Z
        inputs, in_idx, kind = Z.INPUTS, Z.IN_POS, "zlog"
        Xtr, ytr = Z.transform(d["Z_train"]), d["y_train"]
        Xte, yte = Z.transform(d["Z_test_sint"]), d["y_test_sint"]
    else:
        inputs, in_idx, kind = INPUTS, IN_IDX, "raw"
        Xtr, ytr = select(d["X_train"]), d["y_train"]
        Xte, yte = select(d["X_test"]), d["y_test"]
    mu, sd = standardize_fit(Xtr)
    Ztr, Zte = (Xtr - mu) / sd, (Xte - mu) / sd
    # pesos por classe (o MaFaulDa não tem folga e tem proporções diferentes)
    cnt = np.bincount(ytr, minlength=len(CLASSES)).astype(float)
    cw = {i: float(len(ytr) / (len(CLASSES) * c)) for i, c in enumerate(cnt) if c > 0}

    perm = np.random.default_rng(1).permutation(len(Ztr))   # validation_split pega o fim: embaralhar antes
    Ztr, ytr = Ztr[perm], ytr[perm]
    model = build(len(inputs))
    model.fit(Ztr, ytr, validation_split=0.15, epochs=a.epochs, batch_size=32, verbose=0,
              class_weight=cw, shuffle=True,
              callbacks=[tf.keras.callbacks.EarlyStopping(patience=30, restore_best_weights=True)])
    model.summary()
    model.save(out / "model.keras")

    res = {"inputs": list(inputs), "input": kind, "hidden": list(HIDDEN), "params": int(model.count_params())}
    res["keras"] = report(yte, np.argmax(model.predict(Zte, verbose=0), 1), "Keras float32 (teste sintético)")
    rng = np.random.default_rng(0)
    Xrep = Ztr[rng.permutation(len(Ztr))]
    for variant, int8 in (("f32", False), ("int8", True)):
        blob = convert(model, Xrep, int8)
        (out / f"model_{variant}.tflite").write_bytes(blob)
        write_header(out / f"model_data_{variant}.h", blob, mu, sd, variant, a.arena, inputs, in_idx, kind)
        res[variant] = report(yte, tflite_predict(blob, Zte), f"TFLite {variant} (teste sintético)")
        res[variant]["bytes"] = len(blob)
        if zmode and "Z_val_mfd" in d:
            Xv = (Z.transform(d["Z_val_mfd"]) - mu) / sd
            res[variant]["mafaulda_val"] = report(d["y_val_mfd"], tflite_predict(blob, Xv),
                                                  f"TFLite {variant} — MaFaulDa validação (arquivos fora do treino)")
        if zmode and a.runs:
            from .eval_runs import run_inputs
            ys, ps = [], []
            for r in a.runs:
                Xr, yr, _ = run_inputs(Path(r))
                ys.append(yr); ps.append(tflite_predict(blob, (Xr - mu) / sd))
            res[variant]["placas"] = report(np.concatenate(ys), np.concatenate(ps),
                                            f"TFLite {variant} — rodadas nas placas ({len(a.runs)})")
        if a.real and not zmode:
            r = load(a.real)
            res[variant]["real"] = report(r["y"], tflite_predict(blob, (select(r["X"]) - mu) / sd),
                                          f"TFLite {variant} no MaFaulDa")
    print(f"\ntamanho: f32 {res['f32']['bytes']} B | int8 {res['int8']['bytes']} B "
          f"({res['f32']['bytes'] / res['int8']['bytes']:.1f}x menor)")
    json.dump(res, open(out / "metrics.json", "w"), indent=1, default=float)
    shutil.copy(out / f"model_data_{a.variant}.h", FW_HEADER)
    print(f"{FW_HEADER} <- variante {a.variant}. Ative CONFIG_EDGE_USE_MODEL no menuconfig.")


if __name__ == "__main__":
    main()
