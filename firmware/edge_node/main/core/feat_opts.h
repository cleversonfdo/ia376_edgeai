// Opções de compilação da extração de features.
// FEAT_LEGACY = 1 restaura o código original (acumuladores e janela em double)
// para medir o ganho da otimização no mesmo hardware (A/B).
//   ESP-IDF: menuconfig -> Nó de borda IA376 -> "Extração legada (double)"
//   PC:      g++ -DFEAT_LEGACY=1 ...
#pragma once
#ifdef ESP_PLATFORM
#include "sdkconfig.h"
#endif
#ifndef FEAT_LEGACY
#if defined(CONFIG_EDGE_FEAT_LEGACY)
#define FEAT_LEGACY 1
#else
#define FEAT_LEGACY 0
#endif
#endif
