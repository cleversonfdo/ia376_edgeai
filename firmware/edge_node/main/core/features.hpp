// Extração de features do nó L1 — PORTE de sim/features.py (mesma ordem,
// mesmas fórmulas). Testado no PC contra o Python (test/test_features.cpp).
//
// Memória (aprox.): FFT 48 kB + espectros 17 kB + buffer de áudio 3 kB.
// A janela crua (vibração 38,4 kB + corrente 16 kB) fica com quem chama.
#pragma once
#include <cstdint>

#include "feat_opts.h"
#include "rfft.hpp"

namespace feat {

enum Idx : int {
    ACC_RMS_X, ACC_RMS_Y, ACC_RMS_Z,
    VEL_RMS_X, VEL_RMS_Y, VEL_RMS_Z,
    KURT_X, KURT_Y, KURT_Z,
    CREST_X,
    V05X_X, V1X_X, V2X_X, V3X_X,
    V1X_Y, V2X_Y,
    V1X_Z, V2X_Z,
    FR_HZ,
    I_RMS, FE_HZ, I_THD, ECC_SB_DB, BB_SB_DB,
    AUD_DBFS, AUD_B125, AUD_B250, AUD_B500, AUD_B1K, AUD_B2K, AUD_B4K,
    N_FEATURES
};
extern const char* const NAMES[N_FEATURES];

struct Result {
    float v[N_FEATURES];
    bool running;
};

class Extractor {
public:
    bool init();

    // Áudio é processado em fluxo, durante a aquisição (Welch 1024, salto 512):
    // não precisa guardar os 2 s de áudio (64 kB).
    void audio_begin();
    void audio_push(const int16_t* s, int n);

    // vib: N_VIB amostras x 3 eixos intercaladas (x,y,z); cur: N_FFT_CUR
    // primeiras amostras; cur_sum/cur_sumsq: somas sobre TODAS as N_CUR amostras.
    void compute(const int16_t* vib, const int16_t* cur, double cur_sum, double cur_sumsq,
                 int n_cur, Result& out);

    uint32_t audio_us = 0;   // tempo gasto no processamento em fluxo do áudio

    // perfil da última compute() (µs): corrente, vibração no tempo, Welch da
    // vibração, velocidade + rotação + tons, bandas laterais, fecho do áudio
    struct Prof { uint32_t cur, vib_time, vib_fft, vib_spec, sb, aud_fin; } prof{};

private:
    void current(const int16_t* cur, double sum, double sumsq, int n, Result& r);
    void vibration(const int16_t* vib, float fe, Result& r);
    void sidebands(Result& r);
    void audio_finish(Result& r);
    void audio_segment();

    RealFFT fft_;
    // espectros de potência |X|^2 (sem escala)
    static constexpr int VIB_BINS = 1025;     // N_FFT_VIB/2 + 1
    static constexpr int CUR_BINS = 1025;     // até 625 Hz (5a harmônica de 60 Hz = 300 Hz)
    static constexpr int AUD_BINS = 513;
    float* pvib_ = nullptr;   // 3 x VIB_BINS (média de Welch)
    float* pcur_ = nullptr;   // CUR_BINS
    float* paud_ = nullptr;   // AUD_BINS (acumulado)
    float* tmp_ = nullptr;    // VIB_BINS
    int16_t* abuf_ = nullptr; // 1024 últimas amostras de áudio
    int aCount_ = 0, aFill_ = 0, aSeg_ = 0;
#if FEAT_LEGACY
    double aSum_ = 0, aSumSq_ = 0;
#else
    int64_t aSum_ = 0, aSumSq_ = 0;   // somas exatas das amostras int16
#endif
    float a1_ = 0;            // RMS da fundamental de corrente
    bool curOk_ = false;
};

}  // namespace feat
