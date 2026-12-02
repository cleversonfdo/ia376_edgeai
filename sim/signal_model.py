"""Modelo paramétrico de sinais de um motor de indução de 4 polos.

Gera, para uma janela de aquisição, os sinais crus que os sensores do nó
L1 entregariam (já quantizados como os sensores reais):

    vib : int16 (N_vib, 3)  contagens do ADXL345 (3,9 mg/LSB), eixos x, y, z
    cur : int16 (N_cur,)    contagens do ADC de 12 bits (SCT-013 + polarização)
    aud : int16 (N_aud,)    amostras PCM do INMP441 (16 bits)

Falhas modeladas (severidade contínua 0..1):
    unbalance     desbalanceamento   -> 1x radial (x/y em quadratura)
    misalignment  desalinhamento     -> 2x radial, 1x e 2x axial
    looseness     folga mecânica     -> harmônicas 1x..10x, 0,5x, impactos
    broken_bar    barra quebrada     -> bandas (1 ± 2s)·f_e na corrente

Contexto: running (motor ligado), load (0..1) — a carga altera
escorregamento, corrente e, levemente, a vibração.
Causa comum: ext_vib (mm/s) — vibração transmitida pela base por uma fonte
externa, aplicada às duas máquinas para testar a regra de frota no fog.

O modelo é simplificado de propósito: serve para exercitar o pipeline de
borda e para testes controlados, não para substituir dados reais.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import zlib

import numpy as np

from . import config as C

G = 9.80665
FAULTS = ("unbalance", "misalignment", "looseness", "broken_bar")


@dataclass
class MachineState:
    running: bool = True
    load: float = 0.6                       # 0..1
    faults: dict = field(default_factory=lambda: {f: 0.0 for f in FAULTS})
    fr_override: float | None = None        # Hz; usado no replay (tacômetro)
    ext_vib: float = 0.0                    # mm/s RMS transmitidos pela base (causa comum)
    ext_hz: float = 24.0                    # frequência da fonte externa (ex.: compressor vizinho)

    def slip(self) -> float:
        return C.SLIP_MIN + (C.SLIP_MAX - C.SLIP_MIN) * self.load

    def f_elec(self) -> float:
        if self.fr_override is not None:  # inversor: f_e acompanha a rotação
            return self.fr_override * (C.POLES / 2) / (1 - self.slip())
        return C.F_LINE

    def f_rot(self) -> float:
        if self.fr_override is not None:
            return self.fr_override
        return (1 - self.slip()) * C.F_LINE / (C.POLES / 2)


class MachineModel:
    """Uma máquina com assinatura saudável própria (variação entre unidades)."""

    def __init__(self, machine_id: str, seed: int = 0):
        self.machine_id = machine_id
        r = np.random.default_rng(zlib.crc32(f"{machine_id}:{seed}".encode()))
        # Assinatura saudável (velocidade RMS em mm/s) com ±20% entre unidades
        self.h1 = 0.8 * r.uniform(0.8, 1.2)
        self.h2 = 0.30 * r.uniform(0.8, 1.2)
        self.h3 = 0.15 * r.uniform(0.8, 1.2)
        self.axial_ratio = 0.4 * r.uniform(0.8, 1.2)
        self.phase0 = r.uniform(0, 2 * np.pi, size=(10, 3))
        self.res_hz = 900.0 * r.uniform(0.9, 1.1)     # ressonância estrutural
        self.rng = np.random.default_rng(seed)

    # ------------------------------------------------------------------ util
    @staticmethod
    def _vel_to_acc_g(v_mm_s_rms: float, f: float) -> float:
        """Amplitude de pico de aceleração (g) de um tom com v RMS em mm/s."""
        return v_mm_s_rms * 1e-3 * np.sqrt(2) * 2 * np.pi * f / G

    # ------------------------------------------------------------ vibração
    def vibration_g(self, st: MachineState, n: int) -> np.ndarray:
        fs = C.FS_VIB
        t = np.arange(n) / fs
        out = np.zeros((n, 3))
        out[:, 1] += 1.0                         # gravidade no eixo y
        if st.running:
            fr = st.f_rot()
            th = 2 * np.pi * np.cumsum(fr * (1 + 0.001 * np.sin(
                2 * np.pi * 0.3 * t + self.rng.uniform(0, 2 * np.pi)))) / fs
            load_gain = 1 + 0.2 * st.load       # efeito comum da carga
            u = st.faults.get("unbalance", 0.0)
            m = st.faults.get("misalignment", 0.0)
            lo = st.faults.get("looseness", 0.0)

            # amplitudes por harmônica k (1..10) e eixo, em mm/s RMS
            amp = np.zeros((11, 3))
            amp[1, :2] = self.h1 * load_gain + 6.0 * u
            amp[2, :2] = self.h2 * load_gain + 2.5 * m
            amp[3, :2] = self.h3 * load_gain
            amp[1, 2] = self.h1 * self.axial_ratio + 3.0 * m + 0.5 * u
            amp[2, 2] = self.h2 * self.axial_ratio + 4.0 * m
            for k in range(1, 11):              # folga: série harmônica
                amp[k, :2] += 1.5 * lo / k ** 0.5
            # variabilidade natural entre janelas (~8%): temperatura, base,
            # pequenas variações de carga — evita um "saudável" irrealmente estável
            amp *= np.exp(self.rng.normal(0, 0.08, amp.shape))
            for k in range(1, 11):
                fk = k * fr
                if fk >= fs / 2:
                    break
                for ax in range(3):
                    if amp[k, ax] <= 0:
                        continue
                    a = self._vel_to_acc_g(amp[k, ax], fk)
                    ph = self.phase0[k - 1, ax]
                    if k == 1 and ax == 1:      # desbalanceamento: x e y em quadratura
                        ph = self.phase0[0, 0] + np.pi / 2
                    out[:, ax] += a * np.sin(k * th + ph)
            if lo > 0:                          # subharmônica 0,5x
                a = self._vel_to_acc_g(0.8 * lo, 0.5 * fr)
                out[:, :2] += a * np.sin(0.5 * th)[:, None]
                # impactos uma vez por volta excitando a ressonância estrutural
                rev_idx = np.where(np.diff(np.floor(th / (2 * np.pi))) > 0)[0]
                tau = 0.004
                kern_t = np.arange(int(0.03 * fs)) / fs
                kern = np.exp(-kern_t / tau) * np.sin(2 * np.pi * self.res_hz * kern_t)
                imp = np.zeros(n)
                imp[rev_idx] = 0.25 * lo * self.rng.uniform(0.7, 1.3, len(rev_idx))
                imp = np.convolve(imp, kern)[:n]
                out[:, 0] += imp
                out[:, 1] += 0.7 * imp
            # ruído estrutural de banda larga (rolamentos, fluxo de ar)
            bb = self.rng.normal(0, 1, (n, 3))
            spec = np.fft.rfft(bb, axis=0)
            f = np.fft.rfftfreq(n, 1 / fs)
            shape = np.exp(-0.5 * ((f - self.res_hz) / 150) ** 2)[:, None]
            bb = np.fft.irfft(spec * shape, n=n, axis=0)
            bb *= (0.004 * load_gain * (1 + 2 * lo)) / (bb.std(axis=0) + 1e-12)
            out += bb
        # vibração externa transmitida pela base (evento de causa comum)
        if st.ext_vib > 0:
            out += self.ext_vibration_g(st, n)
        # ruído do próprio acelerômetro
        out += self.rng.normal(0, 1, (n, 3)) * np.array(C.VIB_NOISE_G)
        return out

    def ext_vibration_g(self, st: MachineState, n: int, fs: float = C.FS_VIB) -> np.ndarray:
        """Componente da vibração externa (g), eixos x e y; também somada ao
        sinal real do MaFaulDa na injeção ao vivo (tools/falha.py)."""
        t = np.arange(n) / fs
        out = np.zeros((n, 3))
        a = self._vel_to_acc_g(st.ext_vib, st.ext_hz)
        ph = self.rng.uniform(0, 2 * np.pi)
        out[:, 0] = a * np.sin(2 * np.pi * st.ext_hz * t + ph)
        out[:, 1] = 0.8 * a * np.sin(2 * np.pi * st.ext_hz * t + ph + 0.4)
        return out

    # ------------------------------------------------------------ corrente
    def current_a(self, st: MachineState, n: int) -> np.ndarray:
        t = np.arange(n) / C.FS_CUR
        if not st.running:
            return np.zeros(n)
        fe, fr, s = st.f_elec(), st.f_rot(), st.slip()
        i_rms = C.I_RATED_A * (0.35 + 0.65 * st.load)
        ipk = np.sqrt(2) * i_rms
        ph = self.rng.uniform(0, 2 * np.pi)
        w = 2 * np.pi * fe * t + ph
        i = np.sin(w) + 0.02 * np.sin(3 * w + 0.3) + 0.03 * np.sin(5 * w + 1.1)
        # excentricidade dinâmica: f_e ± f_r (cresce com o desbalanceamento)
        ecc_db = -55 + 15 * st.faults.get("unbalance", 0.0)
        a = 10 ** (ecc_db / 20)
        i += a * (np.sin(2 * np.pi * (fe - fr) * t) + np.sin(2 * np.pi * (fe + fr) * t))
        # barra quebrada: (1 ± 2s)·f_e
        bb = st.faults.get("broken_bar", 0.0)
        bb_db = -60 + 25 * bb
        a = 10 ** (bb_db / 20)
        i += a * (np.sin(2 * np.pi * (1 - 2 * s) * fe * t) +
                  np.sin(2 * np.pi * (1 + 2 * s) * fe * t))
        return ipk * i

    # ---------------------------------------------------------------- áudio
    def audio_fs(self, st: MachineState, n: int, vib_level: float) -> np.ndarray:
        """Áudio em fração do fundo de escala (-1..1)."""
        fs = C.FS_AUD
        t = np.arange(n) / fs
        # ruído rosa aproximado (ambiente + ventilação)
        wn = self.rng.normal(0, 1, n)
        spec = np.fft.rfft(wn)
        f = np.fft.rfftfreq(n, 1 / fs)
        spec[1:] /= np.sqrt(f[1:])
        spec[0] = 0
        pink = np.fft.irfft(spec, n=n)
        pink /= pink.std() + 1e-12
        amb = 10 ** (-50 / 20)                  # ambiente: -50 dBFS
        x = amb * pink
        if st.running:
            fe, fr = st.f_elec(), st.f_rot()
            fan = 10 ** (-32 / 20) * (1 + 0.3 * st.load)
            x += fan * pink
            x += 10 ** (-30 / 20) * np.sin(2 * np.pi * 2 * fe * t)   # zumbido magnético
            x += 10 ** (-38 / 20) * np.sin(2 * np.pi * 4 * fe * t)
            # ruído mecânico irradiado, proporcional ao nível de vibração
            # (0,02 g ~ máquina saudável -> -45 dBFS)
            x += 10 ** (-45 / 20) * (vib_level / 0.02) * pink
            lo = st.faults.get("looseness", 0.0)
            if lo > 0:                          # batidas audíveis
                clicks = self.rng.normal(0, 1, n) * (np.sin(2 * np.pi * fr * t) > 0.98)
                x += 0.1 * lo * clicks
        return x

    # -------------------------------------------------------------- janela
    def window(self, st: MachineState, duration_s: float = C.WINDOW_S) -> dict:
        n_v = int(round(duration_s * C.FS_VIB))
        n_c = int(round(duration_s * C.FS_CUR))
        n_a = int(round(duration_s * C.FS_AUD))
        vib_g = self.vibration_g(st, n_v)
        cur_a = self.current_a(st, n_c)
        vib_level = float(np.std(vib_g[:, 0]))
        aud = self.audio_fs(st, n_a, vib_level)
        return {"vib": quantize_vib(vib_g), "cur": quantize_cur(cur_a, self.rng),
                "aud": quantize_aud(aud)}


# ------------------------------------------------------------- quantização
def quantize_vib(vib_g: np.ndarray) -> np.ndarray:
    v = np.clip(vib_g, -C.VIB_RANGE_G, C.VIB_RANGE_G - C.VIB_LSB_G)
    return np.round(v / C.VIB_LSB_G).astype(np.int16)


def quantize_cur(cur_a: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    volts = C.ADC_BIAS_V + cur_a / C.CUR_A_PER_V
    lsb = C.ADC_VREF / 2 ** C.ADC_BITS
    noise_lsb = 2 ** (C.ADC_BITS - C.ADC_ENOB) / np.sqrt(12)
    counts = volts / lsb + rng.normal(0, noise_lsb, len(volts))
    return np.clip(np.round(counts), 0, 2 ** C.ADC_BITS - 1).astype(np.int16)


def quantize_aud(x: np.ndarray) -> np.ndarray:
    return np.clip(np.round(x * 32767), -32768, 32767).astype(np.int16)


# ----------------------------------------------------- conversões inversas
def vib_counts_to_g(v: np.ndarray) -> np.ndarray:
    return v.astype(np.float64) * C.VIB_LSB_G


def cur_counts_to_a(c: np.ndarray) -> np.ndarray:
    lsb = C.ADC_VREF / 2 ** C.ADC_BITS
    x = c.astype(np.float64) * lsb
    return (x - x.mean()) * C.CUR_A_PER_V
