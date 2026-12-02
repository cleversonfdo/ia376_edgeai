"""Serviço do nó fog (L2, "Raspberry Pi"): ingestão, regra de frota e configuração.

- assina ia376/+/features (binário), ia376/+/alert e ia376/+/status
- grava tudo no InfluxDB, com latência fim a fim e bytes por mensagem
- regra de frota (colaboração horizontal): se M1 e M2 desviam juntas no mesmo
  intervalo, a causa é comum (carga, rede, base); se só uma desvia, a falha é
  confirmada naquela máquina
- publica a configuração (limiares) como mensagem RETIDA em ia376/<m>/config
  (colaboração vertical: o nível de cima ajusta a borda sem reflash)
"""
from __future__ import annotations

import json
import os
import time

import paho.mqtt.client as mqtt
from influxdb_client import InfluxDBClient, Point
from influxdb_client.client.write_api import SYNCHRONOUS

import payload as PL

BROKER = os.getenv("MQTT_HOST", "mosquitto")
INFLUX_URL = os.getenv("INFLUX_URL", "http://influxdb:8086")
INFLUX_TOKEN = os.getenv("INFLUX_TOKEN", "ia376-token")
INFLUX_ORG = os.getenv("INFLUX_ORG", "ia376")
INFLUX_BUCKET = os.getenv("INFLUX_BUCKET", "edge")
FLEET_WINDOW_S = float(os.getenv("FLEET_WINDOW_S", "15"))   # ~3 ciclos de 5 s
CONFIG_FILE = os.getenv("CONFIG_FILE", "/config/node_config.json")

DEVIATING = (3, 4)          # suspeito, alarme
VERDICTS = {"ok": 0, "falha_confirmada": 1, "causa_comum": 2, "suspeita_isolada": 3}

latest: dict[str, dict] = {}    # última mensagem de features por máquina
verdict: dict[str, str] = {}

influx = InfluxDBClient(url=INFLUX_URL, token=INFLUX_TOKEN, org=INFLUX_ORG)
write = influx.write_api(write_options=SYNCHRONOUS)


def fleet_rule(m: str, now: float) -> str:
    me = latest[m]
    peers = [v for k, v in latest.items() if k != m and now - v["rx"] <= FLEET_WINDOW_S
             and v["state"] != 0]
    if me["state"] not in DEVIATING:
        return "ok"
    if any(p["state"] in DEVIATING for p in peers):
        return "causa_comum"
    if not peers:                        # sem vizinho ativo para comparar
        return "suspeita_isolada"
    return "falha_confirmada" if me["state"] == 4 else "suspeita_isolada"


def on_features(client, m: str, b: bytes):
    rx_ms = int(time.time() * 1000)
    d = PL.unpack(b)
    d["rx"] = rx_ms / 1000
    latest[m] = d
    v = fleet_rule(m, d["rx"])
    p = (Point("features").tag("machine", m)
         .field("state", d["state"]).field("iso_zone", d["iso_zone"])
         .field("z_max", float(d["z_max"])).field("z_feat", PL.FEATURE_NAMES[d["z_arg"]])
         .field("persist", d["persist"]).field("win_id", d["win_id"])
         .field("t_feat_us", d["t_feat_us"]).field("t_infer_us", d["t_infer_us"])
         .field("ml_class", d["ml_class"]).field("ml_score", float(d["ml_score"]))
         .field("nbytes", d["nbytes"])
         .field("lat_acq_to_fog_ms", rx_ms - d["t_acq_end_ms"])
         .field("lat_pub_to_fog_ms", rx_ms - d["t_pub_ms"])
         .field("fleet_verdict", VERDICTS[v])
         .time(rx_ms * 1_000_000))
    for k, val in d["features"].items():
        p = p.field(k, float(val))
    write.write(INFLUX_BUCKET, record=p)
    if verdict.get(m) != v:
        verdict[m] = v
        ev = {"machine": m, "verdict": v, "win_id": d["win_id"], "t": rx_ms,
              "peers": {k: PL.STATES[x["state"]] for k, x in latest.items() if k != m}}
        client.publish("ia376/fleet/event", json.dumps(ev), qos=1)
        write.write(INFLUX_BUCKET, record=Point("fleet").tag("machine", m)
                    .field("verdict", v).field("code", VERDICTS[v]).time(rx_ms * 1_000_000))
        print("frota:", ev, flush=True)


def on_message(client, userdata, msg):
    parts = msg.topic.split("/")
    if len(parts) != 3:
        return
    _, m, kind = parts
    try:
        if kind == "features":
            on_features(client, m, msg.payload)
        elif kind == "alert":
            a = json.loads(msg.payload)
            write.write(INFLUX_BUCKET, record=Point("alert").tag("machine", m)
                        .field("z", float(a.get("z", 0))).field("feat", a.get("feat", ""))
                        .field("zone", a.get("zone", "")).field("nbytes", len(msg.payload)))
            print("alerta:", m, a, flush=True)
        elif kind == "status":
            s = json.loads(msg.payload)
            p = Point("status").tag("machine", m).field("online", int(bool(s.get("online"))))
            for k in ("heap", "heap_min", "rssi", "cpu_load", "uptime_s"):
                if k in s:
                    p = p.field(k, float(s[k]))
            write.write(INFLUX_BUCKET, record=p)
    except Exception as e:  # um pacote ruim não pode derrubar o fog
        print("erro em", msg.topic, repr(e), flush=True)


def publish_config(client):
    try:
        cfg = json.load(open(CONFIG_FILE))
    except FileNotFoundError:
        return
    for m, c in cfg.items():
        client.publish(f"ia376/{m}/config", json.dumps(c), qos=1, retain=True)
        print("config publicada (retida):", m, c, flush=True)


def on_connect(client, userdata, flags, rc, props=None):
    client.subscribe([("ia376/+/features", 0), ("ia376/+/alert", 1), ("ia376/+/status", 1)])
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
