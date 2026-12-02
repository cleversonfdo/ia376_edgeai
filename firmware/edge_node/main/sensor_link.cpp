#include "sensor_link.hpp"

#include <cstring>

#include "node_config.h"

namespace {
constexpr uint8_t T_REQ = 0x01, T_WIN_START = 0x10, T_VIB = 0x11, T_CUR = 0x12, T_AUD = 0x13,
                  T_WIN_END = 0x1F;
uint16_t crc_tab[256];
bool crc_ready = false;

void crc_init() {
    for (int i = 0; i < 256; ++i) {
        uint16_t c = (uint16_t)(i << 8);
        for (int b = 0; b < 8; ++b) c = (c & 0x8000) ? (uint16_t)((c << 1) ^ 0x1021) : (uint16_t)(c << 1);
        crc_tab[i] = c;
    }
    crc_ready = true;
}
inline uint16_t crc_upd(uint16_t crc, uint8_t b) {
    return (uint16_t)((crc << 8) ^ crc_tab[((crc >> 8) ^ b) & 0xFF]);
}
template <typename T> T rd(const uint8_t* p) { T v; std::memcpy(&v, p, sizeof v); return v; }
}  // namespace

// ====================================================================== IO
#if defined(ESP_PLATFORM)
#include "driver/uart.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "sdkconfig.h"
#if CONFIG_EDGE_SENSOR_LINK_USB_JTAG
#include "driver/usb_serial_jtag.h"
#endif
static int64_t now_us() { return esp_timer_get_time(); }

bool SensorLink::init() {
    crc_init();
#if CONFIG_EDGE_SENSOR_LINK_USB_JTAG
    usb_serial_jtag_driver_config_t c = USB_SERIAL_JTAG_DRIVER_CONFIG_DEFAULT();
    c.rx_buffer_size = 16384;
    c.tx_buffer_size = 1024;
    return usb_serial_jtag_driver_install(&c) == ESP_OK;
#else
    uart_config_t c = {};
    c.baud_rate = CONFIG_EDGE_UART_BAUD;
    c.data_bits = UART_DATA_8_BITS;
    c.parity = UART_PARITY_DISABLE;
    c.stop_bits = UART_STOP_BITS_1;
    c.flow_ctrl = UART_HW_FLOWCTRL_DISABLE;
    c.source_clk = UART_SCLK_DEFAULT;
    if (uart_driver_install(UART_NUM_0, 16384, 1024, 0, nullptr, 0) != ESP_OK) return false;
    if (uart_param_config(UART_NUM_0, &c) != ESP_OK) return false;
    // FIFO de RX com 128 B: o padrão (interrupção com 120 B) deixa só 8 B de
    // folga, 40 us a 2 Mbaud. Com 32 B a folga sobe para ~0,5 ms.
    uart_set_rx_full_threshold(UART_NUM_0, 32);
    uart_set_rx_timeout(UART_NUM_0, 4);   // símbolos de silêncio até esvaziar a FIFO
    return true;
#endif
}

int SensorLink::read(uint8_t* buf, int len, int timeout_ms) {
#if CONFIG_EDGE_SENSOR_LINK_USB_JTAG
    return usb_serial_jtag_read_bytes(buf, len, pdMS_TO_TICKS(timeout_ms));
#else
    return uart_read_bytes(UART_NUM_0, buf, len, pdMS_TO_TICKS(timeout_ms));
#endif
}

void SensorLink::write(const uint8_t* buf, int len) {
#if CONFIG_EDGE_SENSOR_LINK_USB_JTAG
    usb_serial_jtag_write_bytes(buf, len, pdMS_TO_TICKS(50));
#else
    uart_write_bytes(UART_NUM_0, buf, len);
#endif
}
#else   // ---------------------------------------------- PC (teste do parser)
#include <chrono>
#include <cstdio>
FILE* g_link_in = nullptr;   // definido pelo teste
static int64_t now_us() {
    return std::chrono::duration_cast<std::chrono::microseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}
bool SensorLink::init() { crc_init(); return true; }
int SensorLink::read(uint8_t* buf, int len, int) { return (int)std::fread(buf, 1, len, g_link_in); }
void SensorLink::write(const uint8_t*, int) {}
#endif

// ================================================================= protocolo
void SensorLink::send_req() {
    ++req_id_;
    uint8_t f[2 + 3 + 6 + 2];
    f[0] = 0xA5; f[1] = 0x5A; f[2] = T_REQ; f[3] = 6; f[4] = 0;
    uint16_t dur = (uint16_t)(cfg::WINDOW_S * 1000);
    std::memcpy(f + 5, &req_id_, 4);
    std::memcpy(f + 9, &dur, 2);
    uint16_t crc = 0xFFFF;
    for (int i = 2; i < 11; ++i) crc = crc_upd(crc, f[i]);
    f[11] = crc & 0xFF; f[12] = crc >> 8;
    write(f, sizeof f);
}

bool SensorLink::feed(uint8_t b) {
    switch (st_) {
    case St::S1: if (b == 0xA5) st_ = St::S2; break;
    case St::S2: st_ = (b == 0x5A) ? St::TYPE : (b == 0xA5 ? St::S2 : St::S1); break;
    case St::TYPE: type_ = b; st_ = St::L1; break;
    case St::L1: len_ = b; st_ = St::L2; break;
    case St::L2:
        len_ |= (uint16_t)b << 8;
        pos_ = 0;
        st_ = len_ > sizeof(pay_) ? St::S1 : (len_ ? St::PAY : St::C1);
        break;
    case St::PAY: pay_[pos_++] = b; if (pos_ == len_) st_ = St::C1; break;
    case St::C1: crc_rx_ = b; st_ = St::C2; break;
    case St::C2: {
        crc_rx_ |= (uint16_t)b << 8;
        st_ = St::S1;
        uint16_t crc = 0xFFFF;
        crc = crc_upd(crc, type_);
        crc = crc_upd(crc, len_ & 0xFF);
        crc = crc_upd(crc, len_ >> 8);
        for (int i = 0; i < len_; ++i) crc = crc_upd(crc, pay_[i]);
        if (crc == crc_rx_) return true;
        ++crc_errors_;
        break;
    }
    }
    return false;
}

void SensorLink::on_frame(Window& w, feat::Extractor& ex, bool& started, bool& ended) {
    if (type_ == T_WIN_START && len_ >= 34) {
        uint32_t req = rd<uint32_t>(pay_ + 4);
        if (req != req_id_) return;                    // resposta a um pedido antigo
        w.win_id = rd<uint32_t>(pay_);
        w.exp_vib = (int)rd<uint32_t>(pay_ + 14);
        w.exp_cur = (int)rd<uint32_t>(pay_ + 18);
        w.exp_aud = (int)rd<uint32_t>(pay_ + 22);
        w.t_epoch_ms = rd<uint64_t>(pay_ + 26);
        w.n_vib = w.n_cur = w.n_aud = 0;
        w.cur_sum = w.cur_sumsq = 0;
        w.t_local_start_us = now_us();
        ex.audio_begin();
        started = true;
        return;
    }
    if (!started) return;
    if (type_ == T_WIN_END) { ended = true; w.t_local_end_us = now_us(); return; }
    if (len_ < 10) return;
    if (rd<uint32_t>(pay_) != w.win_id) return;
    const int first = (int)rd<uint32_t>(pay_ + 4);
    const int n = rd<uint16_t>(pay_ + 8);
    const int16_t* s = reinterpret_cast<const int16_t*>(pay_ + 10);   // pay_ alinhado: +10 é par
    if (type_ == T_VIB) {
        if (first + n > cfg::N_VIB || len_ != 10 + 6 * n) return;
        std::memcpy(w.vib + 3 * first, s, 6 * n);
        w.n_vib += n;
    } else if (type_ == T_CUR) {
        if (first + n > cfg::N_CUR || len_ != 10 + 2 * n) return;
        for (int i = 0; i < n; ++i) {
            double c = s[i];
            w.cur_sum += c; w.cur_sumsq += c * c;
            if (first + i < cfg::N_FFT_CUR) w.cur[first + i] = s[i];
        }
        w.n_cur += n;
    } else if (type_ == T_AUD) {
        if (first + n > cfg::N_AUD || len_ != 10 + 2 * n) return;
        ex.audio_push(s, n);                           // Welch em fluxo
        w.n_aud += n;
    }
}

bool SensorLink::acquire(Window& w, feat::Extractor& ex, uint32_t timeout_ms) {
    bool started = false, ended = false;
    for (int attempt = 0; attempt < 3 && !started; ++attempt) {
        send_req();
        const int64_t t_req = now_us();
        const int64_t deadline_start = t_req + 1000000;                 // 1 s para começar
        const int64_t deadline_end = t_req + (int64_t)timeout_ms * 1000;
        while (!ended) {
            int64_t t = now_us();
            if ((!started && t > deadline_start) || t > deadline_end) break;
            if (rpos_ == rlen_) {
                int n = read(rbuf_, sizeof rbuf_, 10);
                if (n <= 0) {
#ifndef ESP_PLATFORM
                    return false;   // fim do arquivo no teste
#endif
                    continue;
                }
                rpos_ = 0; rlen_ = n;
            }
            // consome byte a byte e para logo após WIN_END: o resto fica para a próxima
            while (rpos_ < rlen_ && !ended)
                if (feed(rbuf_[rpos_++])) on_frame(w, ex, started, ended);
        }
    }
    return started && ended && w.complete();
}
