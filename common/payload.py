"""Formato binário da mensagem de features (tópico ia376/<maq>/features).

Mesmo layout do struct empacotado do firmware (little-endian):

  off  tipo    campo
   0   u8      ver            (= 1)
   1   u8      state          0 parado | 1 aprendendo | 2 normal | 3 suspeito | 4 alarme
   2   u8      iso_zone       0=A 1=B 2=C 3=D
   3   u8      n_feat
   4   u32     win_id         (número da janela entregue pelo sensor)
   8   u64     t_acq_end_ms   fim da aquisição (epoch ms, SNTP)
  16   u64     t_pub_ms       instante da publicação (epoch ms)
  24   u32     t_feat_us      tempo de extração de features
  28   u32     t_infer_us     tempo de inferência do modelo int8 (0 se ausente)
  32   f32     z_max          maior |z| entre as features monitoradas
  36   u8      z_arg          índice da feature com z_max
  37   u8      persist        ciclos consecutivos acima do limiar
  38   u8      ml_class       classe prevista pelo modelo (255 se ausente)
  39   u8      reserved
  40   f32     ml_score       confiança / escore de anomalia
  44   f32[n]  features       na ordem de FEATURE_NAMES

Tamanho com 31 features: 44 + 124 = 168 B.
"""
import struct

HDR = struct.Struct("<BBBBIQQIIfBBBBf")
VERSION = 1
STATES = ("parado", "aprendendo", "normal", "suspeito", "alarme")
ZONES = "ABCD"
ML_CLASSES = ("normal", "unbalance", "misalignment", "looseness")

FEATURE_NAMES = (
    "acc_rms_x", "acc_rms_y", "acc_rms_z",
    "vel_rms_x", "vel_rms_y", "vel_rms_z",
    "kurt_x", "kurt_y", "kurt_z",
    "crest_x",
    "v05x_x", "v1x_x", "v2x_x", "v3x_x",
    "v1x_y", "v2x_y",
    "v1x_z", "v2x_z",
    "fr_hz",
    "i_rms", "fe_hz", "i_thd", "ecc_sb_db", "bb_sb_db",
    "aud_dbfs", "aud_b125", "aud_b250", "aud_b500", "aud_b1k", "aud_b2k", "aud_b4k",
)


def pack(d: dict) -> bytes:
    feats = d["features"]
    hdr = HDR.pack(VERSION, d["state"], d["iso_zone"], len(feats), d["win_id"],
                   d["t_acq_end_ms"], d["t_pub_ms"], d.get("t_feat_us", 0),
                   d.get("t_infer_us", 0), d["z_max"], d["z_arg"], d["persist"],
                   d.get("ml_class", 255), 0, d.get("ml_score", 0.0))
    return hdr + struct.pack(f"<{len(feats)}f", *feats)


def unpack(b: bytes) -> dict:
    (ver, state, zone, n, win_id, t_acq, t_pub, t_feat, t_inf, zmax, zarg, persist,
     ml_class, _, ml_score) = HDR.unpack_from(b)
    if ver != VERSION:
        raise ValueError(f"versão {ver} desconhecida")
    feats = struct.unpack_from(f"<{n}f", b, HDR.size)
    return {"state": state, "iso_zone": zone, "win_id": win_id, "t_acq_end_ms": t_acq,
            "t_pub_ms": t_pub, "t_feat_us": t_feat, "t_infer_us": t_inf, "z_max": zmax,
            "z_arg": zarg, "persist": persist, "ml_class": ml_class, "ml_score": ml_score,
            "features": dict(zip(FEATURE_NAMES, feats)), "nbytes": len(b)}
