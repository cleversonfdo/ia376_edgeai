# TinyML (papel do L3): dataset → treino → int8 → firmware

| Script | Precisa de TensorFlow? | O que faz |
|---|---|---|
| `make_dataset.py` | não | gera janelas, extrai as 31 features com o MESMO código do nó e salva `.npz` |
| `train_sklearn.py` | não | MLP de referência (mesma arquitetura) + comparação com o z-score do Nível 1 |
| `train.py` | **sim** (TF 2.x, ambiente do Lab 8) | Keras → TFLite float32 e int8 → `model_data.h` no firmware |

## Passo a passo (na raiz do projeto)

```bash
python -m ml.make_dataset --out data/dataset_sint.npz --per-class 600     # ~15 s
python -m ml.train_sklearn --data data/dataset_sint.npz                   # referência
python -m ml.train --data data/dataset_sint.npz --out ml/out              # TF
```

`train.py` grava `ml/out/{model_f32,model_int8}.tflite`, os dois headers e
`metrics.json`, e copia a variante int8 para
`firmware/edge_node/main/model_data.h`. Depois:
`idf.py menuconfig` → "Nó de borda IA376" → **Usar classificador** → build/flash.

Para medir float32 no dispositivo: `--variant f32`, rebuild, compare
`t_infer_us`, flash e RAM com o int8 (o firmware aceita os dois tipos).

Sem TensorFlow local, use o contêiner do L3:

```bash
cd infra
docker compose --profile train run --rm trainer \
  bash -c "pip install -q scikit-learn && python -m ml.train --data data/dataset_sint.npz --out ml/out"
```

## Modo atual do firmware: entrada z (desvio da linha de base) — 22/11

Treinado em features **brutas**, o modelo aprende a máquina e não a falha: nas
rodadas MaFaulDa das placas ele chamou todo o normal de desalinhamento
(acurácia 0,15). Agora a entrada é o **z de cada feature monitorada** em
relação ao normal que a própria placa aprendeu (o detector já calcula), em
`sinal(z)·ln(1+|z|)`, 20 entradas (sem `ecc_sb_db` e `i_thd`, porque a corrente
do replay é sintética). Detalhes em `ml/zfeat.py`.

| Script | O que faz |
|---|---|
| `make_dataset_z.py` | sintético (4 classes, linha de base por máquina) + MaFaulDa só com rotações **fora de 25–35 Hz** (a faixa do cenário das placas fica como teste) |
| `train.py --data data/dataset_z.npz` | detecta o modo z, treina, gera int8/f32 e `model_data.h` (com `INPUT_ZLOG`) |
| `eval_runs.py` | testa o modelo nas rodadas reais (`runs/*/node_m*.csv`), com a linha de base das janelas "aprendendo" |

```bash
# 1) dataset (no .venv; na 1ª vez mede a rotação de cada arquivo do MaFaulDa: alguns minutos)
python -m ml.make_dataset_z --out data/dataset_z.npz --mafaulda dataset
# 2) referência rápida sem TensorFlow, já nas rodadas das placas
python -m ml.eval_runs --sklearn --data data/dataset_z.npz runs/mafaulda_replay_*/ runs_arquivo/mafaulda_replay_20261122_130047/
# 3) treino + int8 + model_data.h (contêiner com TensorFlow)
cd infra && docker compose --profile train run --rm trainer bash -c \
  "pip install -q 'numpy<2' 'scikit-learn<1.6' 'pandas<2.3' 'scipy<1.14' 'tf_keras~=2.16.0' && python -m ml.train --data data/dataset_z.npz --out ml/out --runs runs/mafaulda_replay_*/ && chown -R $(stat -c %u:%g ml) ml/out firmware/edge_node/main/model_data.h"
```

Resultado só com o sintético (antes de incluir o MaFaulDa), nas 3 rodadas
MaFaulDa + 1 demo das placas: normal 2514/2522 correto, desbalanceamento
250/251, demo (4 classes) 99 %; **desalinhamento real 0/178** — no MaFaulDa ele
aparece só na curtose, não no 2X do gerador sintético. Por isso o MaFaulDa
(fora da faixa de teste) entra no treino.

## Modelo (entrada bruta, versão anterior)

- Entradas: 27 das 31 features. Ficam de fora as de **contexto**
  (`fr_hz`, `fe_hz`, `i_rms`: mudam com a carga, não com a falha) e
  `bb_sb_db` (instável com a carga).
- Padronização (média/desvio do treino) feita no firmware, antes de quantizar.
- MLP 27 → 32 → 16 → 4 (ReLU, softmax): **1 492 parâmetros**.
- Classes: normal, desbalanceamento, desalinhamento, folga.

## Separação treino/teste

Por **máquina**: 16 unidades sintéticas (sementes 100–115) no treino e 6
(200–205) só no teste, cada uma com assinatura saudável própria. Carga de 0,2
a 1,0, severidade de 0,1 a 0,8, 20% das janelas normais com vibração externa.

## Resultado de referência (scikit-learn, dados sintéticos)

| Conjunto | Acurácia | F1 macro | Detecção (falha × normal) F1 |
|---|---|---|---|
| Treino (16 máquinas) | 0,985 | 0,986 | 0,990 |
| Teste (6 máquinas nunca vistas) | 0,987 | 0,987 | 0,991 |
| z-score do Nível 1, mesmo teste (só detecção) | — | — | 0,996 |

Revocação da detecção por severidade (teste): 0,91 em 0,1–0,2; 1,00 acima de 0,2.

**Leitura honesta:** em dados sintéticos os dois métodos acertam quase tudo,
porque o gerador produz assinaturas limpas. O que o modelo acrescenta é
**classificar** a falha; o z-score só diz que algo mudou. O teste que importa
é o MaFaulDa (`--real`), em que se espera queda por mudança de domínio.

## Com o MaFaulDa

```bash
python -m ml.make_dataset --out data/dataset_mfd.npz --mafaulda dataset --per-class 200
python -m ml.train_sklearn --data data/dataset_sint.npz --real data/dataset_mfd.npz
python -m ml.train --data data/dataset_sint.npz --real data/dataset_mfd.npz --out ml/out
```

O MaFaulDa não tem folga: a classe `looseness` só aparece no sintético.
