// Barramento de sensor emulado (lado ESP32) — porte de sim/protocol.py.
// Transporte: UART0 (DevKit V1, via CH9102X) ou USB-Serial-JTAG (ESP32-S3).
#pragma once
#include <cstdint>

#include "features.hpp"

struct Window {
    int16_t* vib = nullptr;   // N_VIB x 3 intercalado
    int16_t* cur = nullptr;   // primeiras N_FFT_CUR amostras
    double cur_sum = 0, cur_sumsq = 0;
    int n_vib = 0, n_cur = 0, n_aud = 0;          // amostras recebidas
    int exp_vib = 0, exp_cur = 0, exp_aud = 0;    // anunciadas no WIN_START
    uint32_t win_id = 0;
    uint64_t t_epoch_ms = 0;  // relógio do PC no início da janela
    int64_t t_local_start_us = 0, t_local_end_us = 0;
    bool complete() const { return n_vib == exp_vib && n_cur == exp_cur && n_aud == exp_aud; }
};

class SensorLink {
public:
    bool init();
    // Pede uma janela e bloqueia até WIN_END. O áudio vai direto para o
    // extrator (em fluxo). Retorna false em timeout ou janela incompleta.
    bool acquire(Window& w, feat::Extractor& ex, uint32_t timeout_ms);
    uint32_t crc_errors() const { return crc_errors_; }

private:
    int read(uint8_t* buf, int len, int timeout_ms);
    void write(const uint8_t* buf, int len);
    void send_req();
    // decodificador byte a byte; true quando um quadro válido foi montado
    bool feed(uint8_t b);
    void on_frame(Window& w, feat::Extractor& ex, bool& started, bool& ended);

    enum class St { S1, S2, TYPE, L1, L2, PAY, C1, C2 } st_ = St::S1;
    uint8_t type_ = 0;
    uint16_t len_ = 0, pos_ = 0, crc_rx_ = 0;
    alignas(4) uint8_t pay_[4096];
    uint8_t rbuf_[512];
    int rpos_ = 0, rlen_ = 0;
    uint32_t req_id_ = 0;
    uint32_t crc_errors_ = 0;
};
