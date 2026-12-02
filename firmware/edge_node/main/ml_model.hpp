// Classificador TinyML (TFLite Micro, int8 ou float32) sobre as features da janela.
//
// O modelo é gerado no L3 (ml/train.py) e entra no firmware como
// main/model_data.h, com:
//   namespace model {
//     alignas(16) const unsigned char data[] = {...};  const unsigned int len = ...;
//     constexpr int N_IN = ...;          // entradas
//     constexpr int IN_IDX[N_IN] = {...};// INPUT_ZLOG: posição no z do detector; senão índice em feat::Idx
//     constexpr bool INPUT_ZLOG = true;  // entrada = sinal(z)·ln(1+|z|) do desvio da linha de base
//     constexpr float MEAN[N_IN] = {...}, STD[N_IN] = {...};  // padronização
//     constexpr int N_CLASSES = 4;       // normal, unbalance, misalignment, looseness
//     constexpr int ARENA_BYTES = ...;
//     constexpr const char* VARIANT = "int8" | "f32";
//   }
// Sem CONFIG_EDGE_USE_MODEL, ml_infer devolve 255 (sem modelo).
#pragma once
#include <cstdint>

#include "features.hpp"

namespace ml {
bool init();
// Retorna a classe (0..N-1) ou 255; score = probabilidade da classe; us = tempo.
// z = det::Detector::zraw() (desvio de cada feature monitorada da linha de base).
uint8_t infer(const feat::Result& f, const float* z, float* score, uint32_t* us);
}
