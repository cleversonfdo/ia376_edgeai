"""Pede às placas uma nova linha de base (sem regravar nem desconectar o USB).

Publica, SEM reter, a configuração atual de cada máquina (infra/config/
node_config.json) com "reset_baseline": true em ia376/<m>/config, no broker do
rpi-fog (porta 1883 do notebook, repassada à VM). O nó aplica a configuração e
volta a APRENDENDO: as próximas 20 janelas com o motor ligado formam o novo
"normal". A configuração retida pelo fog continua valendo para o próximo boot.

    python -m tools.node_reset            # m1 e m2
    python -m tools.node_reset m2
    python -m tools.node_reset --status   # só mostra o último status de cada placa
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import paho.mqtt.client as mqtt

ROOT = Path(__file__).resolve().parents[1]


def board_status(c: mqtt.Client, wait_s: float = 2.0) -> dict:
    """Último status (retido) de cada placa: firmware, modelo, uptime."""
    seen: dict = {}

    def on_msg(_c, _u, msg):
        try:
            j = json.loads(msg.payload)
        except ValueError:
            return
        m = msg.topic.split("/")[1]
        # a placa também publica só {"online": 1/0} (aviso de conexão); o status
        # completo (uptime, modelo...) sai a cada 12 ciclos (~1 min) durante a rodada
        if "uptime_s" in j or m not in seen:
            seen[m] = j

    c.on_message = on_msg
    c.subscribe("ia376/+/status", qos=0)
    time.sleep(wait_s)
    c.unsubscribe("ia376/+/status")
    return seen


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    cfg = json.loads((ROOT / "infra/config/node_config.json").read_text())
    machines = args or sorted(cfg)
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="ia376-node-reset")
    c.connect("localhost", 1883, 10)
    c.loop_start()
    st = board_status(c)
    for m in machines:
        s = st.get(m)
        if s is None:
            print(f"{m}: nenhum status recebido (placa ligada e no Wi-Fi?)")
        elif "uptime_s" not in s:
            print(f"{m}: {'conectada ao broker' if s.get('online', 1) else 'DESCONECTADA'} "
                  "(detalhes de firmware chegam ~1 min depois de a rodada começar)")
        else:
            print(f"{m}: uptime {int(s['uptime_s'])} s  ·  modelo={'sim' if s.get('model') else 'não'}  "
                  f"·  extração={s.get('feat_impl', '?')}  ·  RSSI {s.get('rssi', '?')} dBm")
    if "--status" not in sys.argv:
        for m in machines:
            msg = dict(cfg[m], reset_baseline=True)
            c.publish(f"ia376/{m}/config", json.dumps(msg), qos=1, retain=False).wait_for_publish(5)
            print(f"{m}: nova linha de base pedida")
    c.loop_stop()
    c.disconnect()


if __name__ == "__main__":
    main()
