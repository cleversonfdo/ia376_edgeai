"""Extração de features — implementação de REFERÊNCIA (gabarito do firmware).

O firmware (C, ESP-DSP) deve reproduzir estes valores para a mesma janela,
dentro de uma tolerância numérica. Por isso o algoritmo usa só operações
fáceis de portar: janela de Hann, FFT real, Welch com 50% de sobreposição,
busca de pico em ±2 raias e soma de energia do lóbulo.

Saída: vetor float32 de tamanho fixo (FEATURE_NAMES), ~200 B por ciclo.
"""
from __future__ import annotations

import numpy as np

from . import config as C
from .signal_model import G

HANN_ENBW = 1.5
LOBE = 2  # raias de cada lado do pico consideradas como o tom

FEATURE_NAMES = (
    # vibração por eixo (x=radial horiz., y=radial vert., z=axial)
    "acc_rms_x", "acc_rms_y", "acc_rms_z",          # g
    "vel_rms_x", "vel_rms_y", "vel_rms_z",          # mm/s (10-1000 Hz)
    "kurt_x", "kurt_y", "kurt_z",
    "crest_x",
    # assinaturas espectrais (mm/s RMS)
    "v05x_x", "v1x_x", "v2x_x", "v3x_x",
    "v1x_y", "v2x_y",
    "v1x_z", "v2x_z",
    "fr_hz",
    # corrente
    "i_rms", "fe_hz", "i_thd", "ecc_sb_db", "bb_sb_db",
    # áudio
    "aud_dbfs", "aud_b125", "aud_b250", "aud_b500", "aud_b1k", "aud_b2k", "aud_b4k",
)
N_FEATURES = len(FEATURE_NAMES)
RUNNING_I_MIN_A = 0.3   # abaixo disso o motor é considerado parado


# ------------------------------------------------------------------ espectro
def welch_power(x: np.ndarray, nfft: int) -> np.ndarray:
    """Média de |X_k|^2 (lado único, sem escala) sobre segmentos Hann com 50%."""
    w = np.hanning(nfft)
    hop = nfft // 2
    nseg = max(1, (len(x) - nfft) // hop + 1)
    acc = np.zeros(nfft // 2 + 1)
    for s in range(nseg):
        seg = x[s * hop: s * hop + nfft]
        if len(seg) < nfft:
            seg = np.pad(seg, (0, nfft - len(seg)))
        acc += np.abs(np.fft.rfft(seg * w)) ** 2
    return acc / nseg


def power_to_rms2(p: np.ndarray, nfft: int) -> np.ndarray:
    """Converte |X_k|^2 em contribuição para o valor RMS^2 (lado único)."""
    w = np.hanning(nfft)
    return 2.0 * p / (nfft * np.sum(w ** 2))


def tone_rms(rms2: np.ndarray, f0: float, df: float, search: int = 2,
             lobe: int = LOBE) -> tuple[float, float]:
    """RMS de um tom perto de f0: pico em ±search raias, energia em ±lobe raias.

    lobe=0 usa só a raia do pico (corrigida pela ENBW da Hann); é o modo
    usado para bandas laterais próximas da fundamental, onde somar o lóbulo
    inteiro capturaria o vazamento espectral dos 60 Hz.
    """
    k0 = int(round(f0 / df))
    lo, hi = max(1, k0 - search), min(len(rms2) - 1, k0 + search)
    if lo >= hi:
        return 0.0, f0
    k = lo + int(np.argmax(rms2[lo:hi + 1]))
    if lobe == 0:
        return float(np.sqrt(rms2[k] * HANN_ENBW)), k * df
    a, b = max(1, k - lobe), min(len(rms2), k + lobe + 1)
    return float(np.sqrt(np.sum(rms2[a:b]))), k * df


def peak_interp(p: np.ndarray, k: int) -> float:
    """Interpolação parabólica do pico (em raias fracionárias)."""
    if k <= 0 or k >= len(p) - 1:
        return float(k)
    a, b, c = np.log(p[k - 1] + 1e-30), np.log(p[k] + 1e-30), np.log(p[k + 1] + 1e-30)
    d = a - 2 * b + c
    return float(k + (0.5 * (a - c) / d if d != 0 else 0.0))


# ------------------------------------------------------------------ blocos
def current_features(cur_counts: np.ndarray) -> dict:
    lsb = C.ADC_VREF / 2 ** C.ADC_BITS
    i = (cur_counts.astype(np.float64) * lsb)
    i = (i - i.mean()) * C.CUR_A_PER_V
    n = C.N_FFT_CUR
    p = welch_power(i[:n], n)
    r2 = power_to_rms2(p, n)
    df = C.FS_CUR / n
    i_rms = float(np.sqrt(np.mean(i ** 2)))
    out = {"i_rms": i_rms, "fe_hz": 0.0, "i_thd": 0.0}
    if i_rms < RUNNING_I_MIN_A:
        return out
    kmin, kmax = int(20 / df), int(80 / df)
    k = kmin + int(np.argmax(p[kmin:kmax]))
    fe = peak_interp(p, k) * df
    a1, _ = tone_rms(r2, fe, df)
    a3, _ = tone_rms(r2, 3 * fe, df)
    a5, _ = tone_rms(r2, 5 * fe, df)
    out.update(fe_hz=fe, i_thd=float(np.sqrt(a3 ** 2 + a5 ** 2) / (a1 + 1e-12)))
    out["_r2"], out["_df"], out["_a1"] = r2, df, a1
    return out


def vibration_features(vib_counts: np.ndarray, fe: float) -> dict:
    g = vib_counts.astype(np.float64) * C.VIB_LSB_G
    g = g - g.mean(axis=0)                     # remove DC (gravidade)
    n = C.N_FFT_VIB
    df = C.FS_VIB / n
    f = np.arange(n // 2 + 1) * df
    out = {}
    r2 = []
    for ax, name in enumerate("xyz"):
        x = g[:, ax]
        rms = float(np.sqrt(np.mean(x ** 2)))
        out[f"acc_rms_{name}"] = rms
        out[f"kurt_{name}"] = float(np.mean(x ** 4) / (np.mean(x ** 2) ** 2 + 1e-30))
        p = welch_power(x, n)
        rr = power_to_rms2(p, n) * (G * 1e3) ** 2        # (mm/s^2)^2
        band = (f >= C.VEL_BAND_HZ[0]) & (f <= C.VEL_BAND_HZ[1])
        vel2 = np.zeros_like(rr)
        vel2[band] = rr[band] / (2 * np.pi * f[band]) ** 2   # (mm/s)^2
        out[f"vel_rms_{name}"] = float(np.sqrt(np.sum(vel2)))
        r2.append((p, vel2))
    out["crest_x"] = float(np.max(np.abs(g[:, 0])) / (out["acc_rms_x"] + 1e-12))

    # rotação: pico radial (x+y) em [0,94; 1,0]·fe/(P/2) — escorregamento até ~6%.
    # Faixa estreita de propósito: uma fonte externa perto de 1x (ex.: 24 Hz)
    # não deve ser confundida com a rotação.
    fr = 0.0
    if fe > 0:
        fsync = fe / (C.POLES / 2)
        prad = r2[0][0] + r2[1][0]
        kmin, kmax = int(0.94 * fsync / df), int(np.ceil(1.0 * fsync / df))
        k = kmin + int(np.argmax(prad[kmin:kmax + 1]))
        fr = peak_interp(prad, k) * df
    out["fr_hz"] = fr
    for key in ("v05x_x", "v1x_x", "v2x_x", "v3x_x", "v1x_y", "v2x_y", "v1x_z", "v2x_z"):
        mult = {"v05x": 0.5, "v1x": 1, "v2x": 2, "v3x": 3}[key.split("_")[0]]
        ax = "xyz".index(key[-1])
        out[key] = tone_rms(r2[ax][1], mult * fr, df)[0] if fr > 0 else 0.0
    return out


def current_sidebands(cf: dict, fr: float) -> dict:
    if "_r2" not in cf or fr <= 0:
        return {"ecc_sb_db": -100.0, "bb_sb_db": -100.0}
    r2, df, a1, fe = cf["_r2"], cf["_df"], cf["_a1"], cf["fe_hz"]
    s = max(1e-3, 1 - fr * (C.POLES / 2) / fe)
    sb = lambda f0: tone_rms(r2, f0, df, search=1, lobe=0)[0]
    ecc = max(sb(fe - fr), sb(fe + fr))
    bb = max(sb((1 - 2 * s) * fe), sb((1 + 2 * s) * fe))
    db = lambda a: float(20 * np.log10(a / (a1 + 1e-12) + 1e-12))
    return {"ecc_sb_db": db(ecc), "bb_sb_db": db(bb)}


def audio_features(aud: np.ndarray) -> dict:
    x = aud.astype(np.float64) / 32768.0
    n = C.N_FFT_AUD
    r2 = power_to_rms2(welch_power(x, n), n)
    df = C.FS_AUD / n
    f = np.arange(len(r2)) * df
    rms = float(np.sqrt(np.mean((x - x.mean()) ** 2)))
    out = {"aud_dbfs": float(20 * np.log10(rms * np.sqrt(2) + 1e-12))}
    for fc, name in zip(C.AUD_BANDS_HZ, ("b125", "b250", "b500", "b1k", "b2k", "b4k")):
        m = (f >= fc / np.sqrt(2)) & (f < fc * np.sqrt(2))
        e = np.sum(r2[m])
        out[f"aud_{name}"] = float(10 * np.log10(2 * e + 1e-12))
    return out


# ------------------------------------------------------------------ janela
def extract(win: dict) -> dict:
    """win = {'vib': int16 (N,3), 'cur': int16 (N,), 'aud': int16 (N,)}"""
    cf = current_features(win["cur"])
    running = cf["i_rms"] >= RUNNING_I_MIN_A
    vf = vibration_features(win["vib"], cf["fe_hz"] if running else 0.0)
    sb = current_sidebands(cf, vf["fr_hz"])
    af = audio_features(win["aud"])
    feats = {k: v for k, v in {**vf, **cf, **sb, **af}.items() if not k.startswith("_")}
    feats["running"] = bool(running)
    return feats


def to_vector(feats: dict) -> np.ndarray:
    return np.array([feats[k] for k in FEATURE_NAMES], dtype=np.float32)
