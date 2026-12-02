// Regra de detecção do Nível 1 — PORTE de sim/detector.py.
// Linha de base (Welford) -> EMA -> z-score -> persistência; zona ISO 20816.
// Liberação: em alarme, RELEASE_N janelas cruas normais seguidas reiniciam a EMA.
#pragma once
#include <cstdint>

#include "features.hpp"
#include "node_config.h"

namespace det {

enum State : uint8_t { PARADO = 0, APRENDENDO = 1, NORMAL = 2, SUSPEITO = 3, ALARME = 4 };

// features monitoradas (bb_sb_db fica de fora: ver sim/detector.py)
constexpr int MONITORED[] = {
    feat::VEL_RMS_X, feat::VEL_RMS_Y, feat::VEL_RMS_Z, feat::KURT_X, feat::CREST_X,
    feat::V05X_X, feat::V1X_X, feat::V2X_X, feat::V3X_X, feat::V1X_Y, feat::V2X_Y,
    feat::V1X_Z, feat::V2X_Z, feat::ECC_SB_DB, feat::I_THD,
    feat::AUD_DBFS, feat::AUD_B125, feat::AUD_B250, feat::AUD_B500, feat::AUD_B1K,
    feat::AUD_B2K, feat::AUD_B4K};
constexpr int N_MON = sizeof(MONITORED) / sizeof(MONITORED[0]);

struct Output {
    State state;
    uint8_t iso_zone;
    float z_max;
    uint8_t z_arg;     // índice em feat::Idx
    uint8_t persist;
};

class Detector {
public:
    float z_limit = cfg::Z_LIMIT;
    int persist_n = cfg::PERSIST_N;
    float alpha = cfg::EMA_ALPHA;
    int baseline_cycles = cfg::BASELINE_CYCLES;
    int release_n = cfg::RELEASE_N;

    Output update(const feat::Result& f);
    void reset_baseline() { n_ = 0; has_ema_ = false; persist_ = 0; release_ = 0; }
    int baseline_n() const { return n_; }
    // z (com sinal) da janela crua contra a linha de base, na ordem de MONITORED;
    // válido depois da linha de base (estado >= NORMAL). Entrada do modelo TinyML.
    const float* zraw() const { return zraw_; }

private:
    int n_ = 0;
    double mean_[N_MON] = {};
    double m2_[N_MON] = {};
    double ema_[N_MON] = {};
    bool has_ema_ = false;
    int persist_ = 0;
    int release_ = 0;   // janelas cruas normais seguidas durante o alarme
    float zraw_[N_MON] = {};
};

uint8_t iso_zone(float vel_max);

}  // namespace det
