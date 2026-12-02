# TinyML (L3 role): dataset → training → int8 → firmware

| Script | Needs TensorFlow? | What it does |
|---|---|---|
| `make_dataset.py` | no | generates windows, extracts the 31 features with the SAME code as the node and saves `.npz` |
| `train_sklearn.py` | no | reference MLP (same architecture) + comparison with the Level 1 z-score |
| `train.py` | **yes** (TF 2.x, Lab 8 environment) | Keras → TFLite float32 and int8 → `model_data.h` in the firmware |

## Step by step (from the project root)

```bash
python -m ml.make_dataset --out data/dataset_sint.npz --per-class 600     # ~15 s
python -m ml.train_sklearn --data data/dataset_sint.npz                   # reference
python -m ml.train --data data/dataset_sint.npz --out ml/out              # TF
```

`train.py` writes `ml/out/{model_f32,model_int8}.tflite`, both headers and
`metrics.json`, and copies the int8 variant to
`firmware/edge_node/main/model_data.h`. Then:
`idf.py menuconfig` → "Nó de borda IA376" → **Usar classificador** (use classifier) → build/flash.

To measure float32 on the device: `--variant f32`, rebuild, and compare
`t_infer_us`, flash and RAM with int8 (the firmware accepts both types).

Without a local TensorFlow, use the L3 container:

```bash
cd infra
docker compose --profile train run --rm trainer \
  bash -c "pip install -q scikit-learn && python -m ml.train --data data/dataset_sint.npz --out ml/out"
```

## Current firmware mode: z input (deviation from the baseline) — Nov 22

Trained on **raw** features, the model learns the machine rather than the fault:
in the MaFaulDa runs on the boards it labeled every normal window as
misalignment (accuracy 0.15). The input is now the **z of each monitored
feature** relative to the normal that the board itself learned (already
computed by the detector), as `sign(z)·ln(1+|z|)`, 20 inputs (without
`ecc_sb_db` and `i_thd`, because the current in the replay is synthetic).
Details in `ml/zfeat.py`.

| Script | What it does |
|---|---|
| `make_dataset_z.py` | synthetic (4 classes, per-machine baseline) + MaFaulDa only at rotations **outside 25–35 Hz** (the band of the board scenario is kept for testing) |
| `train.py --data data/dataset_z.npz` | detects z mode, trains, generates int8/f32 and `model_data.h` (with `INPUT_ZLOG`) |
| `eval_runs.py` | tests the model on the real runs (`runs/*/node_m*.csv`), with the baseline from the "learning" windows |

```bash
# 1) dataset (in .venv; the first time it measures the rotation of every MaFaulDa file: a few minutes)
python -m ml.make_dataset_z --out data/dataset_z.npz --mafaulda dataset
# 2) quick reference without TensorFlow, on the board runs
python -m ml.eval_runs --sklearn --data data/dataset_z.npz runs/mafaulda_replay_*/ runs_arquivo/mafaulda_replay_20261122_130047/
# 3) training + int8 + model_data.h (container with TensorFlow)
cd infra && docker compose --profile train run --rm trainer bash -c \
  "pip install -q 'numpy<2' 'scikit-learn<1.6' 'pandas<2.3' 'scipy<1.14' 'tf_keras~=2.16.0' && python -m ml.train --data data/dataset_z.npz --out ml/out --runs runs/mafaulda_replay_*/ && chown -R $(stat -c %u:%g ml) ml/out firmware/edge_node/main/model_data.h"
```

Result with synthetic data only (before adding MaFaulDa), on the 3 MaFaulDa
runs + 1 demo run on the boards: normal 2514/2522 correct, unbalance
250/251, demo (4 classes) 99%; **real misalignment 0/178** — in MaFaulDa it
shows up only in kurtosis, not in the 2X of the synthetic generator. That is why
MaFaulDa (outside the test band) is part of the training set.

## Model (raw input, previous version)

- Inputs: 27 of the 31 features. The **context** features are left out
  (`fr_hz`, `fe_hz`, `i_rms`: they change with load, not with the fault), as is
  `bb_sb_db` (unstable with load).
- Standardization (training mean/std) done in the firmware, before quantization.
- MLP 27 → 32 → 16 → 4 (ReLU, softmax): **1,492 parameters**.
- Classes: normal, unbalance, misalignment, looseness.

## Train/test split

By **machine**: 16 synthetic units (seeds 100–115) for training and 6
(200–205) for testing only, each with its own healthy signature. Load from 0.2
to 1.0, severity from 0.1 to 0.8, 20% of the normal windows with external vibration.

## Reference result (scikit-learn, synthetic data)

| Set | Accuracy | Macro F1 | Detection (fault × normal) F1 |
|---|---|---|---|
| Training (16 machines) | 0.985 | 0.986 | 0.990 |
| Test (6 unseen machines) | 0.987 | 0.987 | 0.991 |
| Level 1 z-score, same test (detection only) | — | — | 0.996 |

Detection recall by severity (test): 0.91 at 0.1–0.2; 1.00 above 0.2.

**Honest reading:** on synthetic data both methods get almost everything right,
because the generator produces clean signatures. What the model adds is
**classifying** the fault; the z-score only says that something changed. The
test that matters is MaFaulDa (`--real`), where a drop due to domain shift is expected.

## With MaFaulDa

```bash
python -m ml.make_dataset --out data/dataset_mfd.npz --mafaulda dataset --per-class 200
python -m ml.train_sklearn --data data/dataset_sint.npz --real data/dataset_mfd.npz
python -m ml.train --data data/dataset_sint.npz --real data/dataset_mfd.npz --out ml/out
```

MaFaulDa has no looseness: the `looseness` class appears only in the synthetic data.
