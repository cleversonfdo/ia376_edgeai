// Parâmetros do nó L1 — ESPELHO de sim/config.py. Mudou lá, mude aqui.
#pragma once

namespace cfg {

constexpr float WINDOW_S = 2.0f;

// Vibração (ADXL345 emulado)
constexpr int   FS_VIB     = 3200;
constexpr int   N_VIB      = 6400;          // amostras por eixo na janela
constexpr float VIB_LSB_G  = 0.0039f;
constexpr int   N_FFT_VIB  = 2048;
constexpr float VEL_BAND_LO = 10.0f, VEL_BAND_HI = 1000.0f;

// Corrente (SCT-013-005 + ADC 12 bits)
constexpr int   FS_CUR      = 5000;
constexpr int   N_CUR       = 10000;
constexpr int   N_FFT_CUR   = 8192;
constexpr float CUR_A_PER_V = 5.0f;
constexpr float ADC_VREF    = 3.3f;
constexpr int   ADC_BITS    = 12;
constexpr float RUNNING_I_MIN_A = 0.3f;

// Áudio (INMP441)
constexpr int   FS_AUD    = 16000;
constexpr int   N_AUD     = 32000;
constexpr int   N_FFT_AUD = 1024;
constexpr float AUD_BANDS_HZ[6] = {125, 250, 500, 1000, 2000, 4000};

constexpr int   POLES = 4;
constexpr float G = 9.80665f;

// ISO 20816-3, grupo 2, base rígida (mm/s RMS)
constexpr float ISO_ZONES[3] = {1.4f, 2.8f, 4.5f};

// Detecção (padrões; o fog pode mudar via ia376/<m>/config)
constexpr float EMA_ALPHA = 0.5f;   // 0,3 até 22/11: cauda de 6 janelas após a falha
constexpr float Z_LIMIT   = 3.0f;
constexpr int   PERSIST_N = 3;
// liberação: em ALARME, RELEASE_N janelas cruas seguidas com z <= Z_LIMIT
// reiniciam a EMA (corta a cauda pós-falha). 0 desliga.
constexpr int   RELEASE_N = 2;
constexpr int   BASELINE_CYCLES = 20;

}  // namespace cfg
