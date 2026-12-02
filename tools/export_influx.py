"""Exporta do InfluxDB (fog) os dados de uma rodada com as placas reais.

Gera, na pasta da rodada (a mesma criada pelo feeder, com truth.csv):
  node_m1.csv, node_m2.csv   -> mesmo formato do log do nó virtual (entrada do sim.evaluate)
  status.csv                 -> heap, RSSI, carga de CPU, erros do barramento
  resources.json             -> números da Tabela II do artigo (por máquina)

    python -m tools.export_influx --run runs/demo_20261121_101500
    python -m sim.evaluate --run runs/demo_20261121_101500 \
        --node m1=runs/demo_20261121_101500/node_m1.csv --node m2=runs/demo_20261121_101500/node_m2.csv

O intervalo exportado vai de t0 do feeder (t0.txt) até agora.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from common.payload import FEATURE_NAMES


def query_df(client, flux: str) -> pd.DataFrame:
    df = client.query_api().query_data_frame(flux)
    if isinstance(df, list):
        df = pd.concat(df, ignore_index=True) if df else pd.DataFrame()
    return df


def main():
    from influxdb_client import InfluxDBClient

    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, help="pasta da rodada criada pelo feeder")
    ap.add_argument("--url", default="http://localhost:8086")
    ap.add_argument("--token", default="ia376-token")
    ap.add_argument("--org", default="ia376")
    ap.add_argument("--bucket", default="edge")
    ap.add_argument("--machines", default="m1,m2")
    a = ap.parse_args()

    run = Path(a.run)
    t0 = float((run / "t0.txt").read_text().split()[0])
    start = datetime.fromtimestamp(t0 - 30, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    client = InfluxDBClient(url=a.url, token=a.token, org=a.org, timeout=60_000)
    resources = {}

    for m in a.machines.split(","):
        flux = (f'from(bucket: "{a.bucket}") |> range(start: {start}) '
                f'|> filter(fn: (r) => r._measurement == "features" and r.machine == "{m}") '
                '|> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value") '
                '|> sort(columns: ["_time"])')
        df = query_df(client, flux)
        if df.empty:
            print(f"{m}: nenhum dado em features desde {start}")
            continue
        cols = ["win_id", "state", "iso_zone", "z_max", "z_feat", "persist", "t_feat_us",
                "t_infer_us", "ml_class", "ml_score", "nbytes", "lat_acq_to_fog_ms",
                "lat_pub_to_fog_ms", "lat_fog_to_cloud_ms", "fleet_verdict", *FEATURE_NAMES]
        out = df[["_time", *[c for c in cols if c in df.columns]]].rename(columns={"_time": "t_fog"})
        out["win_id"] = out["win_id"].astype(int)
        out.to_csv(run / f"node_{m}.csv", index=False)

        running = out[out.state >= 1]
        lat = out["lat_acq_to_fog_ms"].astype(float)
        inf = running["t_infer_us"][running["t_infer_us"] > 0] if "t_infer_us" in running else pd.Series(dtype=float)
        resources[m] = {
            "windows": int(len(out)),
            "t_feat_ms_median": float(np.median(running["t_feat_us"]) / 1000) if len(running) else None,
            "t_feat_ms_p95": float(np.percentile(running["t_feat_us"], 95) / 1000) if len(running) else None,
            "t_infer_us_median": float(np.median(inf)) if len(inf) else None,
            "bytes_per_msg": float(out["nbytes"].median()),
            "lat_acq_to_fog_ms_median": float(lat.median()),
            "lat_acq_to_fog_ms_p95": float(lat.quantile(0.95)),
            "lat_fog_to_cloud_ms_median": float(out["lat_fog_to_cloud_ms"].median()) if "lat_fog_to_cloud_ms" in out else None,
            "lat_fog_to_cloud_ms_p95": float(out["lat_fog_to_cloud_ms"].quantile(0.95)) if "lat_fog_to_cloud_ms" in out else None,
        }
        print(f"{m}: {len(out)} janelas -> {run / f'node_{m}.csv'}")

    st = query_df(client, (f'from(bucket: "{a.bucket}") |> range(start: {start}) '
                           '|> filter(fn: (r) => r._measurement == "status") '
                           '|> pivot(rowKey: ["_time", "machine"], columnKey: ["_field"], valueColumn: "_value")'))
    if not st.empty:
        keep = [c for c in ("_time", "machine", "online", "heap", "heap_min", "rssi", "cpu_load",
                            "uptime_s", "win_fail", "crc_err") if c in st.columns]
        st[keep].to_csv(run / "status.csv", index=False)
        for m, g in st.groupby("machine"):
            r = resources.setdefault(m, {})
            if "heap_min" in g:
                r["heap_min_kB"] = float(g["heap_min"].min() / 1024)
            if "cpu_load" in g:
                r["cpu_load_pct_median"] = float(g["cpu_load"].median() * 100)
            if "rssi" in g:
                r["rssi_dbm_median"] = float(g["rssi"].median())

    (run / "resources.json").write_text(json.dumps(resources, indent=1))
    print(json.dumps(resources, indent=1))
    print("\nFirmware (Tabela II): rode `idf.py size` em cada build e anote o total de flash/RAM.")


if __name__ == "__main__":
    main()
