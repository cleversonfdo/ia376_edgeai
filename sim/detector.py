"""Regra de detecção do Nível 1 — implementação de REFERÊNCIA do firmware.

Pipeline por ciclo (slides 16 e 19 do seminário):
  1. contexto: motor parado (i_rms baixo) -> estado 'parado', nada a comparar
  2. linha de base: os primeiros BASELINE_CYCLES ciclos com motor ligado
     estimam média e desvio de cada feature monitorada (Welford)
  3. EMA de cada feature (alpha)
  4. z = (ema - média) / desvio ; z_max = max |z|
  5. persistência: alarme só após PERSIST_N ciclos seguidos com z_max > z_lim
  5b. liberação: em alarme, RELEASE_N ciclos seguidos com o z da janela crua
      <= z_lim reiniciam a EMA no valor atual (corta a cauda pós-falha da EMA)
  6. zona ISO 20816 pela maior velocidade RMS (x, y, z); zona D também alarma

bb_sb_db (barra quebrada) é calculada e enviada, mas não entra no z-score:
com janela de 1,6 s as bandas (1±2s)·f_e ficam a ~5 raias dos 60 Hz e o
piso de vazamento muda com a carga (escorregamento), gerando falso alarme
em mudanças normais de carga. Falhas elétricas estão fora do escopo.
"""
from __future__ import annotations

import numpy as np

from . import config as C
from .features import FEATURE_NAMES

MONITORED = ("vel_rms_x", "vel_rms_y", "vel_rms_z", "kurt_x", "crest_x",
             "v05x_x", "v1x_x", "v2x_x", "v3x_x", "v1x_y", "v2x_y", "v1x_z", "v2x_z",
             "ecc_sb_db", "i_thd",
             "aud_dbfs", "aud_b125", "aud_b250", "aud_b500", "aud_b1k", "aud_b2k", "aud_b4k")
MON_IDX = np.array([FEATURE_NAMES.index(k) for k in MONITORED])
VEL_IDX = np.array([FEATURE_NAMES.index(k) for k in ("vel_rms_x", "vel_rms_y", "vel_rms_z")])

ST_PARADO, ST_APRENDENDO, ST_NORMAL, ST_SUSPEITO, ST_ALARME = range(5)


def iso_zone(vel_max: float) -> int:
    return int(np.searchsorted(C.ISO_ZONES_MM_S, vel_max, side="right"))


class Detector:
    def __init__(self, z_limit=C.Z_LIMIT, persist_n=C.PERSIST_N, alpha=C.EMA_ALPHA,
                 baseline_cycles=C.BASELINE_CYCLES, release_n=C.RELEASE_N):
        self.z_limit, self.persist_n, self.alpha = z_limit, persist_n, alpha
        self.release_n = release_n
        self.release = 0
        self.baseline_cycles = baseline_cycles
        m = len(MONITORED)
        self.n = 0
        self.mean = np.zeros(m)
        self.m2 = np.zeros(m)
        self.ema = None
        self.persist = 0

    def configure(self, cfg: dict):
        """Aplica limiares recebidos pelo tópico config (sem reiniciar)."""
        self.z_limit = cfg.get("z_limit", self.z_limit)
        self.persist_n = cfg.get("persist_n", self.persist_n)
        self.alpha = cfg.get("ema_alpha", self.alpha)
        self.release_n = cfg.get("release_n", self.release_n)

    def std(self) -> np.ndarray:
        sd = np.sqrt(self.m2 / max(1, self.n - 1))
        # piso: evita z enorme em features quase constantes
        return np.maximum(sd, 0.02 * np.abs(self.mean) + 1e-6)

    def update(self, fvec: np.ndarray, running: bool) -> dict:
        x = fvec[MON_IDX].astype(np.float64)
        zone = iso_zone(float(np.max(fvec[VEL_IDX])))
        out = {"iso_zone": zone, "z_max": 0.0, "z_arg": 0, "persist": self.persist}
        if not running:
            self.ema = None          # reinicia o filtro na próxima partida
            self.persist = 0
            self.release = 0
            return {**out, "state": ST_PARADO, "persist": 0}
        if self.n < self.baseline_cycles:      # Welford
            self.n += 1
            d = x - self.mean
            self.mean += d / self.n
            self.m2 += d * (x - self.mean)
            return {**out, "state": ST_APRENDENDO}
        self.ema = x if self.ema is None else self.alpha * x + (1 - self.alpha) * self.ema
        sd = self.std()
        z = (self.ema - self.mean) / sd
        if self.release_n > 0 and self.persist >= self.persist_n:
            zraw = float(np.max(np.abs((x - self.mean) / sd)))
            self.release = self.release + 1 if zraw <= self.z_limit else 0
            if self.release >= self.release_n:      # dados já normais: esquece a falha
                self.ema = x.copy()
                z = (self.ema - self.mean) / sd
                self.release = 0
        else:
            self.release = 0
        k = int(np.argmax(np.abs(z)))
        zmax = float(abs(z[k]))
        self.persist = self.persist + 1 if zmax > self.z_limit else 0
        if self.persist >= self.persist_n or zone == 3:
            state = ST_ALARME
        elif self.persist > 0:
            state = ST_SUSPEITO
        else:
            state = ST_NORMAL
        return {"iso_zone": zone, "z_max": zmax, "z_arg": int(MON_IDX[k]),
                "persist": self.persist, "state": state, "z_vec": z,
                "z_raw": (x - self.mean) / sd}       # entrada do classificador (ml/zfeat.py)
