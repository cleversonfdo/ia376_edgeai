"""Fontes de janelas: gerador sintético e replay do MaFaulDa.

Ambas devolvem o mesmo formato (int16 quantizado como os sensores do nó),
de modo que o firmware não sabe — nem precisa saber — de onde vem o sinal.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly

from . import config as C
from .signal_model import MachineModel, MachineState, quantize_aud, quantize_cur, quantize_vib


class SyntheticSource:
    def __init__(self, machine_id: str, seed: int = 0):
        self.model = MachineModel(machine_id, seed)

    def window(self, st: MachineState, meta: dict) -> tuple[dict, dict]:
        return self.model.window(st), {"source": "synthetic"}


# ------------------------------------------------------------------ MaFaulDa
def mfd_label(cls: str) -> str:
    """Rótulo de gabarito de uma classe/pasta do MaFaulDa."""
    if cls == "normal":
        return "normal"
    if cls == "imbalance":
        return "unbalance"
    if cls.endswith("misalignment"):
        return "misalignment"
    if cls.startswith(("underhang", "overhang")):
        return "bearing"          # rolamento: fora das 4 classes do modelo
    return cls

# Estrutura esperada (pacotes oficiais descompactados):
#   <raiz>/normal/*.csv
#   <raiz>/imbalance/<6g|10g|...|35g>/*.csv
#   <raiz>/horizontal-misalignment/<0.5mm|...|2.0mm>/*.csv
#   <raiz>/vertical-misalignment/<0.51mm|...|1.90mm>/*.csv
# Cada CSV: 250 000 linhas (5 s a 50 kHz), 8 colunas:
#   0 tacômetro | 1-3 acel. "underhang" (axial, radial, tangencial) |
#   4-6 acel. "overhang" (axial, radial, tangencial) | 7 microfone
# ATENÇÃO: confira a ordem das colunas e a sensibilidade dos acelerômetros
# no README do dataset antes de interpretar valores absolutos.
MFD_FS = 50000
# Escala da vibração (V por g). O nominal dos acelerômetros IMI 601A01/604B31 é
# 0,1 V/g, mas com ele a classe NORMAL do MaFaulDa entre 25 e 35 Hz daria 40 a
# 72 mm/s de velocidade radial (mediana 55,7 mm/s, dominada pelo 1x) e 3 a 10 g
# RMS de aceleração: zona D da ISO 20816 numa bancada saudável e saturação do
# ADXL345 (±4 g). Os valores absolutos do arquivo não são confiáveis para esse
# uso, então adotamos uma escala EFETIVA que leva a mediana normal radial a
# 1,2 mm/s (zona A). É um único fator para todas as classes: as razões
# falha/normal (que o detector usa) ficam intactas. Medição: docs/resultados_hw.md.
MFD_VIB_SCALE_V_PER_G = 4.6
MFD_CLASSES = {
    "normal": ("normal", None),
    "imbalance": ("unbalance", 35.0),                # gramas -> severidade = g/35
    "horizontal-misalignment": ("misalignment", 2.0),  # mm -> severidade = mm/2
    "vertical-misalignment": ("misalignment", 1.90),
}


class MaFaulDaSource:
    def __init__(self, root: str | Path, machine_id: str, seed: int = 0,
                 acc_v_per_g: float = MFD_VIB_SCALE_V_PER_G, bearing: str = "underhang"):
        self.root = Path(root)
        self.rng = np.random.default_rng(seed)
        self.acc_v_per_g = acc_v_per_g
        self.cols = (1, 2, 3) if bearing == "underhang" else (4, 5, 6)
        self.model = MachineModel(machine_id, seed)   # só para a corrente sintética
        self.index = self._load_index()
        self._cache: dict[str, np.ndarray] = {}

    # ----------------------------------------------------------- índice
    def _load_index(self) -> list[dict]:
        idx_file = self.root / "index.json"
        if idx_file.exists():
            return json.loads(idx_file.read_text())
        idx = []
        for cls, (fault, scale) in MFD_CLASSES.items():
            for f in sorted((self.root / cls).rglob("*.csv")):
                level = f.parent.name if f.parent.name != cls else ""
                num = re.findall(r"[\d.]+", level)
                sev = 0.0 if scale is None else min(1.0, float(num[0]) / scale) if num else 1.0
                idx.append({"file": str(f.relative_to(self.root)), "class": cls,
                            "fault": fault, "level": level, "severity": round(sev, 3)})
        if not idx:
            raise FileNotFoundError(f"nenhum CSV do MaFaulDa em {self.root}")
        idx_file.write_text(json.dumps(idx, indent=1))
        return idx

    def choose(self, cls: str, level: str | None = None, fr_range=None) -> dict:
        """Sorteia um arquivo da classe/nível; fr_range=[a,b] restringe a rotação (Hz).

        O MaFaulDa varre a rotação de ~12 a ~60 Hz. Sem restringir, cada janela
        "normal" teria uma rotação diferente e a linha de base do z-score ficaria
        larga demais. A rotação de cada arquivo é medida pelo tacômetro na
        primeira vez e guardada em index.json.
        """
        cand = [e for e in self.index if e["class"] == cls and (level is None or e["level"] == level)]
        if fr_range:
            dirty = False
            for e in cand:
                if "fr_hz" not in e:
                    e["fr_hz"] = round(self._tach_freq(self._read(e["file"])[:, 0]), 3)
                    dirty = True
            if dirty:
                (self.root / "index.json").write_text(json.dumps(self.index, indent=1))
            cand = [e for e in cand if fr_range[0] <= e["fr_hz"] <= fr_range[1]]
        if not cand:
            raise ValueError(f"sem arquivos para {cls}/{level} em {fr_range} Hz")
        return cand[self.rng.integers(len(cand))]

    def _read(self, rel: str) -> np.ndarray:
        if rel not in self._cache:
            import pandas as pd
            arr = pd.read_csv(self.root / rel, header=None, dtype=np.float32).to_numpy()
            if len(self._cache) >= 12:      # ~8 MB por arquivo
                self._cache.pop(next(iter(self._cache)))
            self._cache[rel] = arr
        return self._cache[rel]

    @staticmethod
    def _tach_freq(tach: np.ndarray) -> float:
        """Rotação (Hz) pelo período médio entre bordas de subida do tacômetro.

        Contar pulsos é mais robusto que o pico da FFT: um trem de pulsos tem
        harmônicas de amplitude parecida e o pico pode cair em 2x ou 3x.
        """
        lo, hi = np.percentile(tach, [0.5, 99.5])
        if hi - lo < 1e-6:
            return 0.0
        b = tach > (lo + hi) / 2
        edges = np.flatnonzero(~b[:-1] & b[1:])
        if len(edges) < 2:
            return 0.0
        return float(MFD_FS / np.mean(np.diff(edges)))

    # ----------------------------------------------------------- janela
    def file_fr(self, entry: dict) -> float:
        """Rotação (Hz) de um arquivo do índice, medida pelo tacômetro (com cache em memória)."""
        if "fr_hz" not in entry:
            entry["fr_hz"] = round(self._tach_freq(self._read(entry["file"])[:, 0]), 3)
        return entry["fr_hz"]

    def preload(self, files):
        """Lê os arquivos antes de usá-los (injeção ao vivo, em outra thread):
        evita que a 1ª janela da falha atrase lendo um CSV de ~17 MB."""
        for f in files:
            self._read(f)

    def window(self, st: MachineState, meta: dict) -> tuple[dict, dict]:
        entry = self.choose(meta.get("class", "normal"), meta.get("level"), meta.get("fr_range"))
        return self.window_from(entry, st, meta)

    def window_from(self, entry: dict, st: MachineState, meta: dict | None = None) -> tuple[dict, dict]:
        """Janela de 2 s de um arquivo específico (usado pelo gerador de dataset do ML)."""
        meta = meta or {}
        data = self._read(entry["file"])
        n_win = int(C.WINDOW_S * MFD_FS)
        start = int(self.rng.integers(0, len(data) - n_win))
        seg = data[start:start + n_win]
        fr = self._tach_freq(seg[:, 0])

        # vibração: 50 kHz -> 3200 Hz (fator 8/125), eixos x=radial, y=tangencial, z=axial
        ax, rad, tan = (seg[:, c] for c in self.cols)
        g = np.stack([rad, tan, ax], axis=1) / self.acc_v_per_g
        g = resample_poly(g, 8, 125, axis=0)
        res_rad = g[:, 0].copy()                      # p/ o espelho: reamostrado, antes do ruído
        g[:, 1] += 1.0                                # gravidade, como no ADXL345
        if st.ext_vib > 0:
            # vibração externa pela base (causa comum), injetada ao vivo: é uma
            # componente SINTÉTICA somada ao sinal real (o MaFaulDa não tem esse caso)
            g += self.model.ext_vibration_g(st, len(g))
        g += self.rng.normal(0, 1, g.shape) * np.array(C.VIB_NOISE_G)  # ruído do ADXL345
        vib = quantize_vib(g)

        # áudio: 50 kHz -> 16 kHz (8/25); ganho fixo calibrado na classe normal
        mic = resample_poly(seg[:, 7] - seg[:, 7].mean(), 8, 25)
        aud = quantize_aud(mic * float(meta.get("aud_gain", 0.05)))

        # corrente: sintética, coerente com a rotação medida pelo tacômetro
        st2 = MachineState(running=True, load=st.load, fr_override=fr)
        if entry.get("fault") == "unbalance":
            st2.faults["unbalance"] = float(entry["severity"])
        n_cur = int(C.WINDOW_S * C.FS_CUR)
        cur = quantize_cur(self.model.current_a(st2, n_cur), self.model.rng)

        info = {"source": "mafaulda", "file": entry["file"], "offset": start,
                "fr_tach_hz": round(fr, 3), "mfd_class": entry["class"],
                "mfd_level": entry.get("level", ""), "severity": entry.get("severity", ""),
                # espelho para visualização (tools/l0_view.py): eixo radial antes e
                # depois da reamostragem, em g (~0,4 MB por janela; o feeder só grava
                # com --tap).
                "_tap": {"raw_fs": MFD_FS, "raw_rad_g": rad / self.acc_v_per_g,
                         "res_rad_g": res_rad}}
        return {"vib": vib, "cur": cur, "aud": aud}, info
