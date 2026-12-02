"""Emulador dos sensores (PC): atende os pedidos de janela de cada nó.

Cada máquina tem um "endpoint": porta serial (ESP32 real) ou TCP (nó
virtual em Python, para testar o resto do sistema sem hardware).

    python -m sim.feeder --scenario sim/scenarios/demo.json \
        --ep m1=serial:/dev/serial/by-id/usb-...CH9102...:2000000 \
        --ep m2=serial:/dev/serial/by-id/usb-Espressif...:2000000 \
        --mafaulda dataset --out runs

    # sem hardware:
    python -m sim.feeder --scenario sim/scenarios/demo.json --ep m1=tcp:5001 --ep m2=tcp:5002

Gera runs/<cenario>_<data>/truth.csv com o gabarito de cada janela entregue.
Injeção de falhas ao vivo: a cada janela o feeder confere runs/<rodada>/controle.json,
gravado por tools/falha.py (o contêiner não tem rede; a pasta da rodada é o canal).
A falha pedida vale a partir da janela seguinte e entra no truth.csv (colunas
label, inj, inj_seq).
Com --tap, grava também runs/<rodada>/tap/<máquina>.npz (a última janela de
cada máquina: sinal original, reamostrado e o que foi enviado), lido pelo
notebook notebooks/l0_ao_vivo.ipynb. A gravação é feita por outra thread,
DEPOIS do envio da janela, e descarta janelas se atrasar: não interfere no
tempo de resposta às placas.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import queue
import socket
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import config as C
from . import protocol as P
from .scenario import Scenario, label_of
from .signal_model import FAULTS
from .sources import MaFaulDaSource, SyntheticSource

BLOCK_S = 0.020   # 20 ms por bloco: 64 amostras de vibração, 100 de corrente, 320 de áudio


# --------------------------------------------------------------- endpoints
class SerialEndpoint:
    def __init__(self, dev: str, baud: int):
        self.dev, self.baud = dev, baud
        self.name = f"serial:{dev}"
        self.s = None
        self._open()

    def _open(self):
        import serial  # pyserial
        # DTR/RTS em nível inativo ANTES de abrir: nas placas com circuito de
        # auto-reset, abrir a porta com DTR/RTS ativos reinicia o ESP32 ou o
        # prende no modo de gravação.
        s = serial.Serial()
        s.port, s.baudrate, s.timeout = self.dev, self.baud, 0.01
        s.dtr = False
        s.rts = False
        s.open()
        self.s = s

    def reopen(self, timeout_s: float = 15.0):
        """Reabre a porta depois de uma desconexão (ex.: a USB nativa do S3
        some e volta quando o chip reinicia). O link em /dev/serial/by-id
        reaparece com o mesmo nome."""
        import os
        try:
            self.s.close()
        except Exception:
            pass
        t_end = time.time() + timeout_s
        while time.time() < t_end:
            if os.path.exists(self.dev):
                try:
                    self._open()
                    return True
                except OSError:
                    pass
            time.sleep(0.2)
        return False

    def read(self) -> bytes:
        return self.s.read(4096)

    def write(self, b: bytes):
        self.s.write(b)


class TcpEndpoint:
    def __init__(self, port: int):
        self.srv = socket.create_server(("0.0.0.0", port))
        self.name = f"tcp:{port}"
        self.conn = None

    def _ensure(self):
        if self.conn is None:
            self.conn, addr = self.srv.accept()
            self.conn.settimeout(0.01)
            print(f"[{self.name}] conectado: {addr}")

    def read(self) -> bytes:
        self._ensure()
        try:
            b = self.conn.recv(4096)
            if not b:
                self.conn = None
            return b or b""
        except socket.timeout:
            return b""

    def write(self, b: bytes):
        self._ensure()
        self.conn.sendall(b)


def make_endpoint(spec: str):
    kind, _, rest = spec.partition(":")
    if kind == "tcp":
        return TcpEndpoint(int(rest))
    if kind == "serial":
        dev, _, baud = rest.rpartition(":")
        return SerialEndpoint(dev, int(baud or 2000000))
    raise ValueError(spec)


# ------------------------------------------------------------ espelho (tap)
class TapWriter(threading.Thread):
    """Grava a última janela de cada máquina para visualização, fora do caminho
    crítico: fila de 1 posição por máquina (a mais nova substitui a pendente) e
    escrita atômica (arquivo temporário + rename), para o leitor nunca pegar
    um arquivo pela metade."""

    def __init__(self, run_dir: Path):
        super().__init__(daemon=True)
        self.dir = run_dir / "tap"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.q: queue.Queue = queue.Queue()
        self.pending: dict = {}
        self.lock = threading.Lock()

    def offer(self, mid: str, item: dict):
        with self.lock:
            fresh = mid not in self.pending
            self.pending[mid] = item              # substitui a anterior, se ainda não gravada
        if fresh:
            self.q.put(mid)

    def run(self):
        while True:
            mid = self.q.get()
            with self.lock:
                item = self.pending.pop(mid, None)
            if item is None:
                continue
            try:
                arrays = {k: v for k, v in item.items() if isinstance(v, np.ndarray)}
                meta = {k: v for k, v in item.items() if not isinstance(v, np.ndarray)}
                tmp = self.dir / f".{mid}.tmp.npz"
                np.savez(tmp, **arrays, meta=np.array(json.dumps(meta, default=str)))
                os.replace(tmp, self.dir / f"{mid}.npz")
            except Exception as e:                # visualização nunca derruba o feeder
                print(f"[tap] {mid}: {e}")


# ------------------------------------------------------ injeção ao vivo
class LiveControl:
    """Lê <rodada>/controle.json (gravado por tools/falha.py) quando ele muda.

    Formato: {"machines": {"m2": {"seq": 3, "kind": "mafaulda"|"synthetic"|"normal",
              "desc": "...", "set": {...}, "ramp_s": 0, "entries": [...]}}}
    Custo: um stat() por janela; o JSON só é relido quando o arquivo muda.
    """

    def __init__(self, run_dir: Path):
        self.path = run_dir / "controle.json"
        self._mtime = None
        self._data: dict = {}
        self.lock = threading.Lock()

    def get(self, mid: str) -> dict | None:
        with self.lock:
            try:
                mt = self.path.stat().st_mtime_ns
            except FileNotFoundError:
                return None
            if mt != self._mtime:
                try:
                    self._data = json.loads(self.path.read_text())
                    self._mtime = mt
                except (OSError, ValueError) as e:   # arquivo em troca: tenta na próxima janela
                    print(f"[controle] leitura falhou ({e}); mantendo o anterior")
            return self._data.get("machines", {}).get(mid)


def apply_override(p: dict, ov: dict, t_apply: float, now: float) -> dict:
    """Parâmetros do roteiro + a falha injetada ao vivo nesta máquina."""
    p = dict(p)
    if ov.get("kind") == "normal":
        return p
    for f in FAULTS:
        p[f] = 0.0
    p["ext_vib"] = 0.0
    ents = ov.get("entries") or []
    if ents:                                      # arquivos reais escolhidos por tools/falha.py
        p.update(source="mafaulda", live_entries=ents,
                 **{"class": ents[0]["class"], "level": ents[0].get("level", "")})
    ramp = float(ov.get("ramp_s") or 0)
    frac = min(1.0, (now - t_apply) / ramp) if ramp > 0 else 1.0
    for k, v in (ov.get("set") or {}).items():
        p[k] = v * frac if (k in FAULTS and isinstance(v, (int, float))) else v
    p["inj"], p["inj_seq"] = ov.get("desc", ""), ov.get("seq", "")
    return p


# ------------------------------------------------------------------ feeder
class MachineFeeder(threading.Thread):
    def __init__(self, mid, ep, scen: Scenario, t0, truth_writer, lock, mafaulda=None,
                 pace=True, time_scale=1.0, tap: "TapWriter | None" = None,
                 live: "LiveControl | None" = None):
        super().__init__(daemon=True)
        self.mid, self.ep, self.scen, self.t0 = mid, ep, scen, t0
        self.truth, self.lock, self.pace = truth_writer, lock, pace
        self.time_scale = time_scale
        seed = scen.machines[mid].get("seed", 0)
        self.synth = SyntheticSource(mid, seed)
        self.mfd = MaFaulDaSource(mafaulda, mid, seed) if mafaulda else None
        self.win_id = 0
        self.dec = P.Decoder()
        self.tap = tap
        self.live = live
        self.ov, self.ov_t = None, 0.0        # injeção ativa e instante em que passou a valer
        self._seen_seq = 0                    # último pedido lido do controle
        self._ready = None                    # pedido pronto para entrar (arquivos já lidos)

    def run(self):
        while True:
            try:
                # Enquanto uma janela é transmitida (2 s) a porta não é lida e
                # os pedidos se acumulam. Atender todos em fila responderia a
                # pedidos que o nó já abandonou (ele só aceita o req_id atual)
                # e o atraso nunca seria recuperado: atende só o mais recente.
                last_req = None
                for fr in self.dec.feed(self.ep.read()):
                    if fr.type == P.T_REQ:
                        last_req = P.REQ.unpack(fr.payload)
                    elif fr.type == P.T_LOG:
                        print(f"[{self.mid}] {fr.payload.decode(errors='replace')}")
                if last_req is not None:
                    req_id, dur_ms = last_req
                    self.serve(req_id, dur_ms / 1000.0)
            except OSError as e:     # nó reiniciou/desconectou: espera o próximo pedido
                print(f"[{self.mid}] conexão perdida ({e}); aguardando o nó")
                if isinstance(self.ep, TcpEndpoint):
                    self.ep.conn = None
                elif isinstance(self.ep, SerialEndpoint):
                    ok = self.ep.reopen()
                    print(f"[{self.mid}] porta {'reaberta' if ok else 'ainda ausente; tentando de novo'}")
                self.dec = P.Decoder()
                time.sleep(0.5)

    def _live_override(self) -> dict | None:
        """Injeção ativa nesta máquina. Um pedido novo com arquivos do MaFaulDa só
        passa a valer depois que os arquivos foram lidos (em outra thread), para a
        janela não atrasar; até lá segue o estado anterior."""
        c = self.live.get(self.mid) if self.live else None
        seq = int(c.get("seq", 0)) if c else 0
        if seq != self._seen_seq:
            self._seen_seq = seq
            files = [e["file"] for e in (c or {}).get("entries", [])]
            if files and self.mfd is not None:
                print(f"[{self.mid}] injeção #{seq}: lendo {len(files)} arquivo(s) do MaFaulDa")

                def work(c=c, seq=seq):
                    try:
                        self.mfd.preload(files)
                    except Exception as e:
                        print(f"[{self.mid}] injeção #{seq}: falha ao ler arquivos ({e}); ignorada")
                        return
                    if self._seen_seq == seq:     # não sobrepõe um pedido mais novo
                        self._ready = c
                threading.Thread(target=work, daemon=True).start()
            elif files:
                print(f"[{self.mid}] injeção #{seq} ignorada: rodada sem --mafaulda")
            else:
                self._ready = c or {"kind": "normal", "seq": 0}
        if self._ready is not None:
            c, self._ready = self._ready, None
            self.ov = None if c.get("kind") == "normal" else c
            self.ov_t = time.time()
            print(f"[{self.mid}] injeção #{c.get('seq', 0)} em vigor: {c.get('desc', 'normal')}")
        return self.ov

    def serve(self, req_id: int, dur: float):
        t_rel = (time.time() - self.t0) * self.time_scale
        p = self.scen.params_at(self.mid, t_rel)
        ov = self._live_override()
        if ov:
            p = apply_override(p, ov, self.ov_t, time.time())
        st = self.scen.to_state(p)
        if p["source"] == "mafaulda":
            if self.mfd is None:
                raise RuntimeError("cenário pede MaFaulDa, mas --mafaulda não foi informado")
            ents = p.get("live_entries")
            if ents:
                win, info = self.mfd.window_from(ents[int(self.mfd.rng.integers(len(ents)))], st, p)
            else:
                win, info = self.mfd.window(st, p)
        else:
            win, info = self.synth.window(st, p)
        self.win_id += 1
        wid = self.win_id
        with self.lock:
            self.truth.writerow({
                "t_wall": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "t_rel_s": round(t_rel, 3), "machine": self.mid, "win_id": wid,
                "req_id": req_id, "label": label_of(p, info),
                **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in p.items()},
                "file": info.get("file", ""), "fr_tach_hz": info.get("fr_tach_hz", ""),
                "severity_replay": info.get("severity", ""),
                "inj": p.get("inj", ""), "inj_seq": p.get("inj_seq", ""),
            })
        t_send = time.perf_counter()
        self.stream(wid, req_id, win)
        if self.tap is not None:                  # só depois de entregar a janela
            nbytes = sum(a.nbytes for a in (win["vib"], win["cur"], win["aud"]))
            self.tap.offer(self.mid, {
                "machine": self.mid, "win_id": wid, "t_rel_s": round(t_rel, 3),
                "label": label_of(p, info), "source": info.get("source", p["source"]),
                "file": info.get("file", ""), "fr_tach_hz": info.get("fr_tach_hz", ""),
                "mfd_class": info.get("mfd_class", ""), "mfd_level": info.get("mfd_level", ""),
                "load": p.get("load", ""), "inj": p.get("inj", ""), "send_s": round(time.perf_counter() - t_send, 3),
                "payload_bytes": int(nbytes),
                "faults": {k: p.get(k, 0) for k in ("unbalance", "misalignment", "looseness", "broken_bar", "ext_vib")},
                "vib": win["vib"], "aud": win["aud"], "cur": win["cur"],
                **(info.get("_tap") or {}),
            })

    def stream(self, wid, req_id, win):
        vib, cur, aud = win["vib"], win["cur"], win["aud"]
        self.ep.write(P.enc_win_start(wid, req_id, (C.FS_VIB, C.FS_CUR, C.FS_AUD),
                                      (len(vib), len(cur), len(aud))))
        nb = int(np.ceil(len(vib) / (C.FS_VIB * BLOCK_S)))
        sv, sc, sa = (int(fs * BLOCK_S) for fs in (C.FS_VIB, C.FS_CUR, C.FS_AUD))
        t_start = time.perf_counter()
        for b in range(nb):
            out = b"".join((
                P.enc_block(P.T_VIB, wid, b * sv, vib[b * sv:(b + 1) * sv]),
                P.enc_block(P.T_CUR, wid, b * sc, cur[b * sc:(b + 1) * sc]),
                P.enc_block(P.T_AUD, wid, b * sa, aud[b * sa:(b + 1) * sa]),
            ))
            self.ep.write(out)
            if self.pace:   # entrega em tempo real, como um sensor
                dt = t_start + (b + 1) * BLOCK_S - time.perf_counter()
                if dt > 0:
                    time.sleep(dt)
        self.ep.write(P.enc_win_end(wid))


TRUTH_FIELDS = ["t_wall", "t_rel_s", "machine", "win_id", "req_id", "label", "running", "load",
                "ext_vib", "ext_hz", "unbalance", "misalignment", "looseness", "broken_bar",
                "source", "class", "level", "file", "fr_tach_hz", "severity_replay", "inj", "inj_seq"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--ep", action="append", required=True, help="m1=tcp:5001 | m2=serial:DEV:BAUD")
    ap.add_argument("--mafaulda", default=None, help="raiz do MaFaulDa descompactado")
    ap.add_argument("--out", default="runs")
    ap.add_argument("--run-dir", default=None, help="pasta exata da rodada (padrão: <out>/<cenário>_<data>)")
    ap.add_argument("--no-pace", action="store_true", help="não respeitar o tempo real (testes)")
    ap.add_argument("--tap", action="store_true",
                    help="grava a última janela de cada máquina em <rodada>/tap/ (visualização ao vivo)")
    ap.add_argument("--time-scale", type=float, default=1.0,
                    help="acelera o roteiro (ex.: 10 = 10 s de roteiro por segundo real; testes)")
    a = ap.parse_args()

    scen = Scenario(a.scenario)
    run_dir = Path(a.run_dir) if a.run_dir else Path(a.out) / f"{scen.name}_{datetime.now():%Y%m%d_%H%M%S}"
    run_dir.mkdir(parents=True, exist_ok=True)
    fh = open(run_dir / "truth.csv", "w", newline="", buffering=1)
    wr = csv.DictWriter(fh, fieldnames=TRUTH_FIELDS, extrasaction="ignore")
    wr.writeheader()
    (run_dir / "scenario.json").write_text(Path(a.scenario).read_text())
    lock = threading.Lock()
    t0 = time.time()
    (run_dir / "t0.txt").write_text(f"{t0}\n")
    print(f"cenário '{scen.name}' ({scen.duration:.0f} s de eventos) -> {run_dir}")
    tap = None
    if a.tap:
        tap = TapWriter(run_dir)
        tap.start()
        print(f"  espelho para visualização: {run_dir / 'tap'}")
    live = LiveControl(run_dir)
    print(f"  injeção ao vivo: python -m tools.falha ... (lê {live.path})")
    for spec in a.ep:
        mid, _, ep = spec.partition("=")
        MachineFeeder(mid, make_endpoint(ep), scen, t0, wr, lock, a.mafaulda,
                      pace=not a.no_pace, time_scale=a.time_scale, tap=tap, live=live).start()
        print(f"  {mid}: {ep}")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("encerrado")


if __name__ == "__main__":
    main()
