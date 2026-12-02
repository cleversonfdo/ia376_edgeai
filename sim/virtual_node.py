"""Nó L1 virtual (software-in-the-loop): faz em Python o que o firmware fará.

Serve para três coisas:
  1. desenvolver e testar o fog (MQTT, InfluxDB, Grafana, regra de frota)
     antes de o firmware ficar pronto;
  2. gabarito do firmware: mesmas features e mesma regra de detecção;
  3. linha de base de desempenho "PC" para comparar com o ESP32.

    python -m sim.virtual_node --machine m1 --feeder localhost:5001 --mqtt localhost --cycle 5
"""
from __future__ import annotations

import argparse
import csv
import json
import socket
import time
from pathlib import Path

import numpy as np

from common import payload as PL

from . import config as C
from . import features as F
from . import protocol as P
from .detector import Detector


class Node:
    def __init__(self, a):
        self.a = a
        self.mid = a.machine
        host, port = a.feeder.split(":")
        self.sock = socket.create_connection((host, int(port)))
        self.sock.settimeout(10)
        self.dec, self.asm = P.Decoder(), P.WindowAssembler()
        self.det = Detector()
        self.cycle = a.cycle
        self.idle_cycle = a.idle_cycle
        self.req_id = 0
        self.prev_state = 0
        self.mqtt = None
        if a.mqtt:
            import paho.mqtt.client as mqtt
            self.mqtt = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"vnode-{self.mid}")
            self.mqtt.will_set(f"ia376/{self.mid}/status", json.dumps({"online": False}), 1, True)
            self.mqtt.on_message = self.on_config
            self.mqtt.connect(a.mqtt, 1883)
            self.mqtt.subscribe(f"ia376/{self.mid}/config", 1)
            self.mqtt.loop_start()
            self.mqtt.publish(f"ia376/{self.mid}/status",
                              json.dumps({"online": True, "fw": "virtual-node"}), 1, True)
        self.log = None
        if a.log:
            Path(a.log).parent.mkdir(parents=True, exist_ok=True)
            self.log = csv.writer(open(a.log, "w", newline="", buffering=1))
            self.log.writerow(["win_id", "t_acq_end_ms", "state", "iso_zone", "z_max", "z_feat",
                               "persist", "t_feat_us", "nbytes", *F.FEATURE_NAMES])

    def on_config(self, client, userdata, msg):
        cfg = json.loads(msg.payload)
        self.det.configure(cfg)
        self.cycle = cfg.get("cycle_s", self.cycle)
        print(f"[{self.mid}] config aplicada: {cfg}")

    def acquire(self):
        self.req_id += 1
        self.sock.sendall(P.enc_req(self.req_id, int(C.WINDOW_S * 1000)))
        while True:
            for fr in self.dec.feed(self.sock.recv(65536)):
                r = self.asm.on_frame(fr)
                if r:
                    return r

    def run(self):
        while True:
            t_cycle = time.time()
            win_id, _, win = self.acquire()
            t_acq_end = int(time.time() * 1000)
            t0 = time.perf_counter()
            feats = F.extract(win)
            fvec = F.to_vector(feats)
            t_feat_us = int((time.perf_counter() - t0) * 1e6)
            d = self.det.update(fvec, feats["running"])
            msg = {**d, "win_id": win_id, "t_acq_end_ms": t_acq_end,
                   "t_pub_ms": int(time.time() * 1000), "t_feat_us": t_feat_us,
                   "features": fvec.tolist()}
            b = PL.pack(msg)
            if self.mqtt:
                self.mqtt.publish(f"ia376/{self.mid}/features", b, qos=0)
                if d["state"] == 4 and self.prev_state != 4:   # transição para alarme
                    self.mqtt.publish(f"ia376/{self.mid}/alert", json.dumps({
                        "win_id": win_id, "z": round(d["z_max"], 2),
                        "feat": F.FEATURE_NAMES[d["z_arg"]],
                        "zone": PL.ZONES[d["iso_zone"]], "t": t_acq_end}), qos=1)
            self.prev_state = d["state"]
            if self.log:
                self.log.writerow([win_id, t_acq_end, d["state"], d["iso_zone"], round(d["z_max"], 3),
                                   F.FEATURE_NAMES[d["z_arg"]], d["persist"], t_feat_us, len(b),
                                   *np.round(fvec, 5)])
            print(f"[{self.mid}] win {win_id:5d} {PL.STATES[d['state']]:10s} "
                  f"zona {PL.ZONES[d['iso_zone']]} z={d['z_max']:6.2f} "
                  f"({F.FEATURE_NAMES[d['z_arg']]}) {len(b)} B")
            period = self.cycle if feats["running"] else self.idle_cycle  # context-awareness
            time.sleep(max(0.0, period - (time.time() - t_cycle)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--machine", required=True)
    ap.add_argument("--feeder", default="localhost:5001")
    ap.add_argument("--mqtt", default=None, help="host do broker (omita para rodar sem MQTT)")
    ap.add_argument("--cycle", type=float, default=5.0, help="período do ciclo com motor ligado (s)")
    ap.add_argument("--idle-cycle", type=float, default=15.0, help="período com motor parado (s)")
    ap.add_argument("--log", default=None, help="CSV local com as saídas de cada ciclo")
    Node(ap.parse_args()).run()


if __name__ == "__main__":
    main()
