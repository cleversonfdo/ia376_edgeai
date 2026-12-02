// Teste do parser do barramento de sensor no PC: lê um fluxo de bytes gerado
// pelo feeder (com lixo entre as janelas), remonta as janelas com o mesmo
// código do firmware e grava as features para comparação com o Python.
#include <cstdio>
#include <vector>

#include "features.hpp"
#include "node_config.h"
#include "sensor_link.hpp"

extern FILE* g_link_in;

int main(int argc, char** argv) {
    g_link_in = std::fopen(argv[1], "rb");
    FILE* fo = std::fopen(argv[2], "w");
    std::vector<int16_t> vib(cfg::N_VIB * 3), cur(cfg::N_FFT_CUR);
    feat::Extractor ex;
    ex.init();
    SensorLink link;
    link.init();
    Window w;
    w.vib = vib.data();
    w.cur = cur.data();
    int ok = 0;
    for (int i = 0; i < 10; ++i) {
        if (!link.acquire(w, ex, 5000)) break;
        feat::Result r;
        ex.compute(w.vib, w.cur, w.cur_sum, w.cur_sumsq, w.n_cur, r);
        std::fprintf(fo, "%u", w.win_id);
        for (int k = 0; k < feat::N_FEATURES; ++k) std::fprintf(fo, ",%.7g", r.v[k]);
        std::fprintf(fo, "\n");
        ++ok;
    }
    std::printf("%d janelas remontadas, %u erros de CRC\n", ok, link.crc_errors());
    return 0;
}
