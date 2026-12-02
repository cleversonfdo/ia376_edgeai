"""Ingestor da nuvem (L3): recebe o que a ponte do rpi-fog entrega e grava no InfluxDB.

Tópicos (chegam pelo broker da nuvem, via ponte MQTT do fog):
  ia376/<m>/fogdata   JSON do fog: features decodificadas + veredito da frota
  ia376/fleet/event   mudança de veredito de uma máquina
  ia376/<m>/status    saúde do nó (heap, RSSI, CPU...)
  ia376/<m>/alert     alerta imediato do nó
  ia376/fog/bridge_state  1/0: ponte do fog conectada/caída (notificação do Mosquitto)

Os pontos de features recebem o tempo de CHEGADA AO FOG (rx_fog_ms): se o enlace
fog->nuvem cair, a fila da ponte é descarregada depois e a linha do tempo no
Grafana continua correta. A diferença entre a chegada à nuvem e a chegada ao fog
vira o campo lat_fog_to_cloud_ms (atraso do enlace L2->L3, incluindo a fila).

Grava pela API HTTP v2 do InfluxDB (line protocol), em lotes, com nova tentativa:
só depende de paho-mqtt e da biblioteca padrão.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request

import paho.mqtt.client as mqtt

BROKER = os.getenv("MQTT_HOST", "cloud-broker")
INFLUX_URL = os.getenv("INFLUX_URL", "http://influxdb:8086")
INFLUX_TOKEN = os.getenv("INFLUX_TOKEN", "ia376-token")
INFLUX_ORG = os.getenv("INFLUX_ORG", "ia376")
INFLUX_BUCKET = os.getenv("INFLUX_BUCKET", "edge")
FLUSH_S = float(os.getenv("FLUSH_S", "1.0"))


# ------------------------------------------------------------- line protocol
def _esc_key(s: str) -> str:
    return s.replace("\\", "\\\\").replace(",", "\\,").replace("=", "\\=").replace(" ", "\\ ")


def _fval(v) -> str:
    # tipos iguais aos já gravados no bucket (inteiro "i", real, texto)
    if isinstance(v, bool):
        return f"{int(v)}i"
    if isinstance(v, int):
        return f"{v}i"
    if isinstance(v, float):
        return repr(v)
    s = str(v).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{s}"'


def line(measurement: str, tags: dict, fields: dict, t_ms: int) -> str:
    tag_s = "".join(f",{_esc_key(k)}={_esc_key(str(v))}" for k, v in tags.items())
    field_s = ",".join(f"{_esc_key(k)}={_fval(v)}" for k, v in fields.items())
    return f"{_esc_key(measurement)}{tag_s} {field_s} {int(t_ms) * 1_000_000}"


# ------------------------------------------------------- conversão das mensagens
FOG_INT = ("state", "iso_zone", "persist", "win_id", "t_feat_us", "t_infer_us",
           "ml_class", "nbytes", "lat_acq_to_fog_ms", "lat_pub_to_fog_ms", "fleet_verdict")


def fogdata_line(m: str, d: dict, rx_cloud_ms: int) -> str:
    f = {k: int(d[k]) for k in FOG_INT}
    f["z_max"] = float(d["z_max"])
    f["z_feat"] = str(d["z_feat"])
    f["ml_score"] = float(d["ml_score"])
    f["lat_fog_to_cloud_ms"] = int(rx_cloud_ms - d["rx_fog_ms"])
    for k, v in d["features"].items():
        f[k] = float(v)
    return line("features", {"machine": m}, f, d["rx_fog_ms"])


def fleet_line(ev: dict) -> str:
    return line("fleet", {"machine": ev["machine"]},
                {"verdict": str(ev["verdict"]), "code": int(ev["code"])}, ev["t"])


def status_line(m: str, s: dict, rx_ms: int) -> str:
    f = {"online": int(bool(s.get("online")))}
    for k in ("heap", "heap_min", "rssi", "cpu_load", "uptime_s", "win_fail", "crc_err"):
        if k in s:
            f[k] = float(s[k])
    return line("status", {"machine": m}, f, rx_ms)


def alert_line(m: str, a: dict, nbytes: int, rx_ms: int) -> str:
    return line("alert", {"machine": m},
                {"z": float(a.get("z", 0)), "feat": str(a.get("feat", "")),
                 "zone": str(a.get("zone", "")), "nbytes": int(nbytes)}, rx_ms)


def to_line(topic: str, payload: bytes, rx_ms: int) -> str | None:
    parts = topic.split("/")
    if parts == ["ia376", "fleet", "event"]:
        return fleet_line(json.loads(payload))
    if parts == ["ia376", "fog", "bridge_state"]:     # notificação da ponte: 1 conectada, 0 caiu
        return line("bridge", {"fog": "rpi-fog"}, {"up": int(payload.strip() or b"0")}, rx_ms)
    if len(parts) != 3:
        return None
    _, m, kind = parts
    if kind == "fogdata":
        return fogdata_line(m, json.loads(payload), rx_ms)
    if kind == "status":
        return status_line(m, json.loads(payload), rx_ms)
    if kind == "alert":
        return alert_line(m, json.loads(payload), len(payload), rx_ms)
    return None


# ---------------------------------------------------------------- escrita
class Writer:
    """Acumula linhas e grava em lote; se o InfluxDB falhar, guarda e tenta de novo."""

    def __init__(self, url=INFLUX_URL, token=INFLUX_TOKEN, org=INFLUX_ORG,
                 bucket=INFLUX_BUCKET, flush_s=FLUSH_S, max_buf=200_000):
        self.endpoint = f"{url}/api/v2/write?org={org}&bucket={bucket}&precision=ns"
        self.token, self.flush_s, self.max_buf = token, flush_s, max_buf
        self.buf: list[str] = []
        self.lock = threading.Lock()

    def add(self, ln: str):
        with self.lock:
            self.buf.append(ln)
            if len(self.buf) > self.max_buf:      # proteção de memória
                del self.buf[: len(self.buf) - self.max_buf]

    def flush(self) -> int:
        with self.lock:
            batch, self.buf = self.buf, []
        if not batch:
            return 0
        req = urllib.request.Request(self.endpoint, data="\n".join(batch).encode(), method="POST",
                                     headers={"Authorization": f"Token {self.token}",
                                              "Content-Type": "text/plain; charset=utf-8"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                r.read()
            return len(batch)
        except (urllib.error.URLError, OSError) as e:
            detail = e.read().decode(errors="replace")[:200] if isinstance(e, urllib.error.HTTPError) else ""
            if isinstance(e, urllib.error.HTTPError) and 400 <= e.code < 500 and e.code != 429:
                # recusa definitiva (sintaxe, tipo de campo, 422...): repetir travaria
                # a fila inteira atrás deste lote; descarta e registra
                print(f"InfluxDB recusou {len(batch)} pontos ({e}) {detail}; lote descartado", flush=True)
                return 0
            print(f"falha ao gravar {len(batch)} pontos ({e}); nova tentativa", flush=True)
            with self.lock:
                self.buf = batch + self.buf
            return 0

    def run(self):
        while True:
            time.sleep(self.flush_s)
            self.flush()


writer = Writer()


def on_message(client, userdata, msg):
    rx_ms = int(time.time() * 1000)
    try:
        ln = to_line(msg.topic, msg.payload, rx_ms)
        if ln:
            writer.add(ln)
    except Exception as e:
        print("erro em", msg.topic, repr(e), flush=True)


def on_connect(client, userdata, flags, rc, props=None):
    client.subscribe([("ia376/+/fogdata", 1), ("ia376/fleet/event", 1),
                      ("ia376/+/status", 1), ("ia376/+/alert", 1),
                      ("ia376/fog/bridge_state", 1)])
    print("ingestor conectado ao broker da nuvem", flush=True)


def main():
    threading.Thread(target=writer.run, daemon=True).start()
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="cloud-ingest",
                    clean_session=False)          # sessão persistente: não perde QoS 1
    c.on_connect, c.on_message = on_connect, on_message
    while True:
        try:
            c.connect(BROKER, 1883)
            break
        except OSError:
            print("aguardando broker da nuvem...", flush=True)
            time.sleep(2)
    c.loop_forever()


if __name__ == "__main__":
    main()
