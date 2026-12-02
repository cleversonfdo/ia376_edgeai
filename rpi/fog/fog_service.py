"""Serviço do nó fog (L2), roda no rpi-fog: ingestão local, regra de frota e configuração.

- assina ia376/+/features (binário, 168 B), vindos dos ESP32 pelo broker local
- aplica a regra de frota (colaboração horizontal): se M1 e M2 desviam juntas no
  mesmo intervalo, a causa é comum (carga, rede, base); se só uma desvia, a falha
  é confirmada naquela máquina
- publica a configuração (limiares) RETIDA em ia376/<m>/config (colaboração
  vertical: o nível de cima ajusta a borda sem reflash)
- entrega à nuvem (L3) SEM esperar por ela: publica ia376/<m>/fogdata (JSON,
  QoS 1) no broker local; a ponte do Mosquitto (bridge.conf) leva à nuvem e
  guarda em fila enquanto o enlace estiver fora. O fog não conhece o banco da
  nuvem, e a latência medida aqui não inclui gravação nenhuma.

Só depende de paho-mqtt.
"""
from __future__ import annotations

import json
import os
import time

import paho.mqtt.client as mqtt

import payload as PL

BROKER = os.getenv("MQTT_HOST", "localhost")
FLEET_WINDOW_S = float(os.getenv("FLEET_WINDOW_S", "15"))   # ~3 ciclos de 5 s
CONFIG_FILE = os.getenv("CONFIG_FILE", "/opt/fog/config/node_config.json")

DEVIATING = (3, 4)          # suspeito, alarme
VERDICTS = {"ok": 0, "falha_confirmada": 1, "causa_comum": 2, "suspeita_isolada": 3}


class Fleet:
    """Estado da frota e regra de decisão (sem E/S: testável isoladamente)."""

    def __init__(self, window_s: float = FLEET_WINDOW_S):
        self.window_s = window_s
        self.latest: dict[str, dict] = {}   # última mensagem de features por máquina
        self.verdict: dict[str, str] = {}

    def rule(self, m: str, now: float) -> str:
        me = self.latest[m]
        peers = [v for k, v in self.latest.items() if k != m
                 and now - v["rx"] <= self.window_s and v["state"] != 0]
        if me["state"] not in DEVIATING:
            return "ok"
        if any(p["state"] in DEVIATING for p in peers):
            return "causa_comum"
        if not peers:                        # sem vizinho ativo para comparar
            return "suspeita_isolada"
        return "falha_confirmada" if me["state"] == 4 else "suspeita_isolada"

    def ingest(self, m: str, raw: bytes, rx_ms: int) -> tuple[dict, dict | None]:
        """Processa uma mensagem de features. Devolve (fogdata, evento_de_frota|None)."""
        d = PL.unpack(raw)
        d["rx"] = rx_ms / 1000
        self.latest[m] = d
        v = self.rule(m, d["rx"])
        fogdata = {
            "machine": m,
            "rx_fog_ms": rx_ms,
            "win_id": d["win_id"],
            "state": d["state"],
            "iso_zone": d["iso_zone"],
            "z_max": float(d["z_max"]),
            "z_feat": PL.FEATURE_NAMES[d["z_arg"]],
            "persist": d["persist"],
            "t_feat_us": d["t_feat_us"],
            "t_infer_us": d["t_infer_us"],
            "ml_class": d["ml_class"],
            "ml_score": float(d["ml_score"]),
            "nbytes": d["nbytes"],
            "lat_acq_to_fog_ms": rx_ms - d["t_acq_end_ms"],
            "lat_pub_to_fog_ms": rx_ms - d["t_pub_ms"],
            "fleet_verdict": VERDICTS[v],
            "features": {k: float(x) for k, x in d["features"].items()},
        }
        ev = None
        if self.verdict.get(m) != v:
            self.verdict[m] = v
            ev = {"machine": m, "verdict": v, "code": VERDICTS[v], "win_id": d["win_id"],
                  "t": rx_ms,
                  "peers": {k: PL.STATES[x["state"]] for k, x in self.latest.items() if k != m}}
        return fogdata, ev


fleet = Fleet()


def on_message(client, userdata, msg):
    rx_ms = int(time.time() * 1000)          # carimbo de chegada ao fog, antes de tudo
    parts = msg.topic.split("/")
    if len(parts) != 3 or parts[2] != "features":
        return
    m = parts[1]
    try:
        fogdata, ev = fleet.ingest(m, msg.payload, rx_ms)
        client.publish(f"ia376/{m}/fogdata", json.dumps(fogdata, separators=(",", ":")), qos=1)
        if ev:
            client.publish("ia376/fleet/event", json.dumps(ev), qos=1)
            print("frota:", ev, flush=True)
    except Exception as e:  # um pacote ruim não pode derrubar o fog
        print("erro em", msg.topic, repr(e), flush=True)


def publish_config(client):
    try:
        cfg = json.load(open(CONFIG_FILE))
    except FileNotFoundError:
        print("sem arquivo de configuração:", CONFIG_FILE, flush=True)
        return
    for m, c in cfg.items():
        client.publish(f"ia376/{m}/config", json.dumps(c), qos=1, retain=True)
        print("config publicada (retida):", m, c, flush=True)


def on_connect(client, userdata, flags, rc, props=None):
    client.subscribe([("ia376/+/features", 0)])
    publish_config(client)


def main():
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="fog-service")
    c.on_connect, c.on_message = on_connect, on_message
    while True:
        try:
            c.connect(BROKER, 1883)
            break
        except OSError:
            print("aguardando broker...", flush=True)
            time.sleep(2)
    c.loop_forever()


if __name__ == "__main__":
    main()
