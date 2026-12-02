// Teste de equivalência no PC: lê janelas geradas pelo Python, roda o mesmo
// código C++ do firmware (features + detector) e grava um CSV para comparação.
//   g++ -O2 -std=c++17 -I../main/core test_core.cpp ../main/core/*.cpp -o test_core
//   ./test_core vectors.bin out.csv
#include <chrono>
#include <cstdio>
#include <vector>

#include "detector.hpp"
#include "features.hpp"
#include "node_config.h"
#include "payload.hpp"

int main(int argc, char** argv) {
    if (argc < 3) { std::fprintf(stderr, "uso: %s vectors.bin out.csv\n", argv[0]); return 1; }
    FILE* fi = std::fopen(argv[1], "rb");
    FILE* fo = std::fopen(argv[2], "w");
    if (!fi || !fo) return 1;
    feat::Extractor ex;
    if (!ex.init()) { std::fprintf(stderr, "init falhou\n"); return 1; }
    det::Detector dt;
    std::fprintf(fo, "win,state,iso_zone,z_max,z_arg,persist,t_us");
    for (int i = 0; i < feat::N_FEATURES; ++i) std::fprintf(fo, ",%s", feat::NAMES[i]);
    std::fprintf(fo, "\n");
    uint32_t hdr[3];
    int win = 0;
    while (std::fread(hdr, 4, 3, fi) == 3) {
        std::vector<int16_t> vib(hdr[0] * 3), cur(hdr[1]), aud(hdr[2]);
        if (std::fread(vib.data(), 2, vib.size(), fi) != vib.size()) break;
        if (std::fread(cur.data(), 2, cur.size(), fi) != cur.size()) break;
        if (std::fread(aud.data(), 2, aud.size(), fi) != aud.size()) break;
        ex.audio_begin();
        for (size_t i = 0; i < aud.size(); i += 320)      // em fluxo, blocos de 20 ms
            ex.audio_push(aud.data() + i, (int)std::min<size_t>(320, aud.size() - i));
        double s = 0, ss = 0;
        for (int16_t c : cur) { s += c; ss += (double)c * c; }
        auto t0 = std::chrono::steady_clock::now();
        feat::Result r;
        ex.compute(vib.data(), cur.data(), s, ss, (int)cur.size(), r);
        det::Output o = dt.update(r);
        long us = (long)std::chrono::duration_cast<std::chrono::microseconds>(
                      std::chrono::steady_clock::now() - t0).count() + ex.audio_us;
        std::fprintf(fo, "%d,%d,%d,%.6g,%s,%d,%ld", win++, o.state, o.iso_zone, o.z_max,
                     feat::NAMES[o.z_arg], o.persist, us);
        for (int i = 0; i < feat::N_FEATURES; ++i) std::fprintf(fo, ",%.7g", r.v[i]);
        std::fprintf(fo, "\n");
    }
    std::printf("%d janelas; payload %zu B\n", win, sizeof(FeaturePayload));
    return 0;
}
