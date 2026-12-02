// Mensagem binária do tópico ia376/<m>/features — mesmo layout de
// common/payload.py (little-endian, empacotada). 44 B + 4*n_feat.
#pragma once
#include <cstdint>

#include "features.hpp"

#pragma pack(push, 1)
struct FeaturePayload {
    uint8_t  ver;            // 1
    uint8_t  state;
    uint8_t  iso_zone;
    uint8_t  n_feat;
    uint32_t win_id;
    uint64_t t_acq_end_ms;
    uint64_t t_pub_ms;
    uint32_t t_feat_us;
    uint32_t t_infer_us;
    float    z_max;
    uint8_t  z_arg;
    uint8_t  persist;
    uint8_t  ml_class;       // 255 = sem modelo
    uint8_t  reserved;
    float    ml_score;
    float    features[feat::N_FEATURES];
};
#pragma pack(pop)

static_assert(sizeof(FeaturePayload) == 44 + 4 * feat::N_FEATURES, "layout do payload");
