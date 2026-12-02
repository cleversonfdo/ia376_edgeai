"""Entrada do classificador TinyML: desvio em relação ao "normal" da própria máquina.

Por quê: as features brutas mudam de máquina para máquina (e do gerador
sintético para o MaFaulDa: áudio ~27 dB abaixo, outro nível axial...). Um
modelo treinado em features brutas aprende a máquina, não a falha — no
MaFaulDa ele chamou todo o normal de desalinhamento. O detector do nó já
aprende a linha de base de cada máquina (média e desvio das 22 features
monitoradas); o modelo recebe o z de cada feature, que é ~0 no normal de
QUALQUER máquina. Assim o modelo aprende o PADRÃO do desvio (qual feature
subiu, quanto), que é o que caracteriza o tipo de falha.

Entrada = sinal(z)·ln(1+|z|) (comprime z de 3 a 40 para 1,4 a 3,7) de 20 das
22 features monitoradas: ficam de fora as de corrente (ecc_sb_db, i_thd),
porque no replay do MaFaulDa a corrente é sintética e o desbalanceamento é
injetado nela — o modelo aprenderia o artefato.
"""
from __future__ import annotations

import numpy as np

from sim.detector import MONITORED, MON_IDX
from sim.features import FEATURE_NAMES

EXCLUDE = ("ecc_sb_db", "i_thd")
INPUTS = tuple(k for k in MONITORED if k not in EXCLUDE)
IN_POS = np.array([MONITORED.index(k) for k in INPUTS])   # posição no vetor z do detector
N_BASE = 20                                               # = BASELINE_CYCLES do nó


def baseline(Xraw: np.ndarray):
    """Média e desvio (com o mesmo piso do detector) de janelas normais brutas (31 features)."""
    xb = Xraw[:, MON_IDX].astype(np.float64)
    mu = xb.mean(0)
    sd = np.sqrt(((xb - mu) ** 2).sum(0) / max(1, len(xb) - 1))
    return mu, np.maximum(sd, 0.02 * np.abs(mu) + 1e-6)


def zvec(Xraw: np.ndarray, mu, sd) -> np.ndarray:
    """z das 22 features monitoradas (mesma ordem do detector)."""
    return ((Xraw[:, MON_IDX].astype(np.float64) - mu) / sd).astype(np.float32)


def transform(Z22: np.ndarray) -> np.ndarray:
    """z (22) -> entrada do modelo (20): sinal(z)·ln(1+|z|)."""
    z = Z22[:, IN_POS]
    return (np.sign(z) * np.log1p(np.abs(z))).astype(np.float32)


__all__ = ["INPUTS", "IN_POS", "N_BASE", "baseline", "zvec", "transform", "FEATURE_NAMES"]
