#include "ml_model.hpp"

#include "sdkconfig.h"

#if CONFIG_EDGE_USE_MODEL
#include <cmath>

#include "esp_log.h"
#include "esp_timer.h"
#include "model_data.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"
// esp-tflite-micro >= 1.4: o esquema fica em tensorflow/lite/micro/schema/
// e já vem incluído por micro_interpreter.h
#ifndef TFLITE_SCHEMA_VERSION
#define TFLITE_SCHEMA_VERSION 3
#endif

namespace {
const char* TAG = "ml";
alignas(16) uint8_t arena[model::ARENA_BYTES];
tflite::MicroInterpreter* interp = nullptr;
TfLiteTensor *in = nullptr, *out = nullptr;
}

namespace ml {

bool init() {
    const tflite::Model* m = tflite::GetModel(model::data);
    if (m->version() != TFLITE_SCHEMA_VERSION) {
        ESP_LOGE(TAG, "versão do esquema incompatível");
        return false;
    }
    static tflite::MicroMutableOpResolver<4> resolver;
    resolver.AddFullyConnected();
    resolver.AddSoftmax();
    resolver.AddQuantize();
    resolver.AddDequantize();
    static tflite::MicroInterpreter it(m, resolver, arena, sizeof arena);
    if (it.AllocateTensors() != kTfLiteOk) {
        ESP_LOGE(TAG, "AllocateTensors falhou (arena pequena?)");
        return false;
    }
    interp = &it;
    in = it.input(0);
    out = it.output(0);
    ESP_LOGW(TAG, "modelo %s (entrada %s) carregado: %u B, arena usada %u B", model::VARIANT,
             model::INPUT, model::len, (unsigned)it.arena_used_bytes());
    return true;
}

uint8_t infer(const feat::Result& f, const float* z, float* score, uint32_t* us) {
    if (!interp) { *score = 0; *us = 0; return 255; }
    int64_t t0 = esp_timer_get_time();
    // aceita modelo int8 (padrão) ou float32 (comparação no dispositivo)
    for (int i = 0; i < model::N_IN; ++i) {
        float x;
        if constexpr (model::INPUT_ZLOG) {          // desvio da linha de base, comprimido
            const float zi = z[model::IN_IDX[i]];
            x = std::copysign(std::log1p(std::fabs(zi)), zi);
        } else {
            x = f.v[model::IN_IDX[i]];
        }
        x = (x - model::MEAN[i]) / model::STD[i];
        if (in->type == kTfLiteInt8) {
            int q = (int)std::lround(x / in->params.scale) + in->params.zero_point;
            in->data.int8[i] = (int8_t)(q < -128 ? -128 : (q > 127 ? 127 : q));
        } else {
            in->data.f[i] = x;
        }
    }
    if (interp->Invoke() != kTfLiteOk) { *us = 0; return 255; }
    int best = 0;
    if (out->type == kTfLiteInt8) {
        for (int c = 1; c < model::N_CLASSES; ++c)
            if (out->data.int8[c] > out->data.int8[best]) best = c;
        *score = (out->data.int8[best] - out->params.zero_point) * out->params.scale;
    } else {
        for (int c = 1; c < model::N_CLASSES; ++c)
            if (out->data.f[c] > out->data.f[best]) best = c;
        *score = out->data.f[best];
    }
    *us = (uint32_t)(esp_timer_get_time() - t0);
    return (uint8_t)best;
}

}  // namespace ml

#else   // ------------------------------------------------- sem modelo
namespace ml {
bool init() { return false; }
uint8_t infer(const feat::Result&, const float*, float* score, uint32_t* us) { *score = 0; *us = 0; return 255; }
}
#endif
