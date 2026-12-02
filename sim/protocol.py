"""Protocolo binário do "barramento de sensor emulado" (PC <-> ESP32).

O PC faz o papel dos sensores (ADXL345, SCT-013/ADC, INMP441). O nó pede uma
janela (REQ), como se habilitasse a aquisição, e o PC entrega os blocos em
tempo real, intercalados, na taxa de amostragem de cada sensor.

Quadro (little-endian):
    0xA5 0x5A | type:u8 | len:u16 | payload[len] | crc16:u16
    crc16 = CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) sobre type+len+payload

Tipos:
    0x01 REQ        ESP->PC  req_id:u32, duration_ms:u16
    0x10 WIN_START  PC->ESP  win_id:u32, req_id:u32, fs_vib:u16, fs_cur:u16,
                             fs_aud:u16, n_vib:u32, n_cur:u32, n_aud:u32, t_epoch_ms:u64
                             (t_epoch_ms: relógio do PC no início da janela — o PC também
                             hospeda o fog, então o nó usa este carimbo e dispensa SNTP)
    0x11 VIB        PC->ESP  win_id:u32, first:u32, n:u16, int16[n*3] (x,y,z intercalados)
    0x12 CUR        PC->ESP  win_id:u32, first:u32, n:u16, int16[n]  (contagens ADC)
    0x13 AUD        PC->ESP  win_id:u32, first:u32, n:u16, int16[n]  (PCM)
    0x1F WIN_END    PC->ESP  win_id:u32
    0x02 LOG        ESP->PC  texto UTF-8 (depuração)

O win_id não carrega rótulo: é só o número de série da janela, como o
carimbo de um sensor. O gabarito fica no PC e é cruzado depois pelo win_id.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

SYNC = b"\xA5\x5A"
T_REQ, T_LOG = 0x01, 0x02
T_WIN_START, T_VIB, T_CUR, T_AUD, T_WIN_END = 0x10, 0x11, 0x12, 0x13, 0x1F
BLOCK_HDR = struct.Struct("<IIH")
WIN_START = struct.Struct("<IIHHHIIIQ")
REQ = struct.Struct("<IH")
MAX_PAYLOAD = 4096


def crc16_ccitt(data: bytes, crc: int = 0xFFFF) -> int:
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


# tabela para acelerar (mesmo resultado da função acima)
_CRC_TAB = [crc16_ccitt(bytes([i]), 0) for i in range(256)]


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc = ((crc << 8) & 0xFFFF) ^ _CRC_TAB[((crc >> 8) ^ b) & 0xFF]
    return crc


def encode(ftype: int, payload: bytes) -> bytes:
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("payload grande demais")
    body = struct.pack("<BH", ftype, len(payload)) + payload
    return SYNC + body + struct.pack("<H", crc16(body))


def enc_req(req_id: int, duration_ms: int) -> bytes:
    return encode(T_REQ, REQ.pack(req_id, duration_ms))


def enc_win_start(win_id, req_id, fs, n, t_epoch_ms: int | None = None) -> bytes:
    if t_epoch_ms is None:
        import time
        t_epoch_ms = int(time.time() * 1000)
    return encode(T_WIN_START, WIN_START.pack(win_id, req_id, *fs, *n, t_epoch_ms))


def enc_block(ftype: int, win_id: int, first: int, samples: np.ndarray) -> bytes:
    s = np.ascontiguousarray(samples, dtype="<i2")
    n = s.shape[0]
    return encode(ftype, BLOCK_HDR.pack(win_id, first, n) + s.tobytes())


def enc_win_end(win_id: int) -> bytes:
    return encode(T_WIN_END, struct.pack("<I", win_id))


@dataclass
class Frame:
    type: int
    payload: bytes


class Decoder:
    """Decodificador incremental (máquina de estados, como no firmware)."""

    def __init__(self):
        self.buf = bytearray()
        self.crc_errors = 0

    def feed(self, data: bytes) -> list[Frame]:
        self.buf += data
        out = []
        while True:
            i = self.buf.find(SYNC)
            if i < 0:
                del self.buf[:-1]
                break
            if i:
                del self.buf[:i]
            if len(self.buf) < 5:
                break
            ftype, ln = struct.unpack_from("<BH", self.buf, 2)
            if ln > MAX_PAYLOAD:
                del self.buf[:2]
                continue
            total = 2 + 3 + ln + 2
            if len(self.buf) < total:
                break
            body = bytes(self.buf[2:5 + ln])
            (crc,) = struct.unpack_from("<H", self.buf, 5 + ln)
            if crc == crc16(body):
                out.append(Frame(ftype, body[3:]))
                del self.buf[:total]
            else:
                self.crc_errors += 1
                del self.buf[:2]
        return out


class WindowAssembler:
    """Remonta uma janela a partir dos blocos (referência para o firmware)."""

    def __init__(self):
        self.win = None

    def on_frame(self, fr: Frame):
        """Retorna (win_id, req_id, dict) quando a janela termina."""
        if fr.type == T_WIN_START:
            win_id, req_id, fv, fc, fa, nv, nc, na, t_ms = WIN_START.unpack(fr.payload)
            self.win = {"win_id": win_id, "req_id": req_id, "t_epoch_ms": t_ms,
                        "vib": np.zeros((nv, 3), np.int16), "cur": np.zeros(nc, np.int16),
                        "aud": np.zeros(na, np.int16), "got": 0}
        elif fr.type in (T_VIB, T_CUR, T_AUD) and self.win is not None:
            win_id, first, n = BLOCK_HDR.unpack_from(fr.payload)
            if win_id != self.win["win_id"]:
                return None
            data = np.frombuffer(fr.payload[BLOCK_HDR.size:], dtype="<i2")
            key = {T_VIB: "vib", T_CUR: "cur", T_AUD: "aud"}[fr.type]
            if key == "vib":
                self.win[key][first:first + n] = data.reshape(n, 3)
            else:
                self.win[key][first:first + n] = data
            self.win["got"] += n
        elif fr.type == T_WIN_END and self.win is not None:
            w, self.win = self.win, None
            return w["win_id"], w["req_id"], {k: w[k] for k in ("vib", "cur", "aud")}
        return None
