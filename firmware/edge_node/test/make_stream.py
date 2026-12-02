"""Gera um fluxo de bytes do feeder (3 janelas + lixo) e as features esperadas."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from sim import config as C, features as F, protocol as P  # noqa: E402
from sim.signal_model import MachineModel, MachineState  # noqa: E402

out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
m = MachineModel("m1", seed=3)
rng = np.random.default_rng(0)
stream, ref = bytearray(), []
for wid, sev in zip((7, 8, 9), (0.0, 0.3, 0.6)):
    st = MachineState(load=0.6); st.faults["unbalance"] = sev
    w = m.window(st)
    ref.append([wid, *F.to_vector(F.extract(w))])
    stream += b"I (123) log de texto do ESP32 \xa5 lixo\n" + rng.integers(0, 256, 50, dtype=np.uint8).tobytes()
    stream += P.enc_win_start(wid, wid - 6, (C.FS_VIB, C.FS_CUR, C.FS_AUD), (len(w["vib"]), len(w["cur"]), len(w["aud"])), 123)
    sv, sc, sa = 64, 100, 320
    for b in range(100):
        stream += P.enc_block(P.T_VIB, wid, b * sv, w["vib"][b * sv:(b + 1) * sv])
        stream += P.enc_block(P.T_CUR, wid, b * sc, w["cur"][b * sc:(b + 1) * sc])
        stream += P.enc_block(P.T_AUD, wid, b * sa, w["aud"][b * sa:(b + 1) * sa])
    stream += P.enc_win_end(wid)
(out / "stream.bin").write_bytes(bytes(stream))
np.savetxt(out / "stream_ref.csv", np.array(ref), delimiter=",", fmt="%.7g")
print(len(stream), "bytes")
