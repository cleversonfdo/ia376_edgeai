"""Roteiro de eventos (falhas, carga, causa comum) ao longo do tempo.

Formato JSON:
{
  "name": "...",
  "machines": {"m1": {"seed": 11}, "m2": {"seed": 22}},
  "initial": {"running": true, "load": 0.6},
  "events": [
    {"t": 0,   "machines": ["m1","m2"], "set":  {"load": 0.6}},
    {"t": 300, "machines": ["m2"],      "ramp": {"unbalance": [0.0, 0.5]}, "dur": 300},
    {"t": 900, "machines": ["m2"],      "set":  {"source": "mafaulda", "class": "imbalance", "level": "20g"}}
  ]
}
Chaves aceitas em "set": running, load, ext_vib, ext_hz, as falhas
(unbalance, misalignment, looseness, broken_bar) e, para replay,
source ("synthetic" | "mafaulda"), class, level.
"""
from __future__ import annotations

import json
from pathlib import Path

from .signal_model import FAULTS, MachineState

NUMERIC = ("load", "ext_vib", "ext_hz") + FAULTS


class Scenario:
    def __init__(self, path: str | Path):
        self.spec = json.loads(Path(path).read_text())
        self.name = self.spec.get("name", Path(path).stem)
        self.machines = self.spec["machines"]
        self.events = sorted(self.spec.get("events", []), key=lambda e: e["t"])
        self.duration = max([e["t"] + e.get("dur", 0) for e in self.events] + [0])

    def params_at(self, machine: str, t: float) -> dict:
        p = {"running": True, "load": 0.6, "ext_vib": 0.0, "ext_hz": 24.0,
             "source": "synthetic", "class": "normal", "level": None, "fr_range": None,
             **{f: 0.0 for f in FAULTS}}
        p.update(self.spec.get("initial", {}))
        for e in self.events:
            if e["t"] > t:
                break
            if machine not in e.get("machines", list(self.machines)):
                continue
            p.update(e.get("set", {}))
            dur = max(e.get("dur", 0), 1e-9)
            frac = min(1.0, (t - e["t"]) / dur)
            for k, (a, b) in e.get("ramp", {}).items():
                p[k] = a + (b - a) * frac
        return p

    @staticmethod
    def to_state(p: dict) -> MachineState:
        st = MachineState(running=bool(p["running"]), load=float(p["load"]),
                          ext_vib=float(p["ext_vib"]), ext_hz=float(p["ext_hz"]))
        st.faults = {f: float(p[f]) for f in FAULTS}
        return st


def label_of(p: dict, info: dict, min_sev: float = 0.05) -> str:
    """Rótulo de gabarito: 'parado', 'normal' ou a falha dominante."""
    if not p["running"]:
        return "parado"
    if info.get("source") == "mafaulda":
        from .sources import mfd_label
        return mfd_label(info.get("mfd_class", "normal"))
    sev = {f: p[f] for f in FAULTS}
    f, s = max(sev.items(), key=lambda kv: kv[1])
    return f if s >= min_sev else "normal"
