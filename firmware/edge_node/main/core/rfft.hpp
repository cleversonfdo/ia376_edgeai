// FFT real (Hann + espectro de potência) sem dependências: roda no ESP32,
// no ESP32-S3 e no PC (teste de equivalência com sim/features.py).
//
// Técnica: FFT complexa de N/2 pontos sobre z[m] = x[2m] + j·x[2m+1] e
// separação par/ímpar. Twiddles de uma tabela de cosseno de 1/4 de onda
// (maxN/4+1 floats = 8 kB para maxN = 8192). Memória total para maxN = 8192:
// 8 kB (cossenos) + 32 kB (buffer) + 12 kB (janelas de 1024 e 2048 pontos) = 52 kB.
//
// Janela de Hann: tabelas fixas para os dois tamanhos que se alternam a cada
// ciclo (áudio 1024, vibração 2048); a de 8192 (corrente) é calculada na hora
// em precisão simples (cosf, FPU). Com FEAT_LEGACY volta o comportamento
// original (uma tabela só, recalculada em double a cada troca de tamanho, e
// 8192 cossenos double por janela de corrente) — mantido para medir o ganho.
#pragma once
#include <cstddef>
#include <cstdint>

class RealFFT {
public:
    // maxN: maior FFT real usada (potência de 2). Aloca a tabela e o buffer.
    bool init(int maxN);
    void deinit();

    // p[k] = |X_k|^2, k = 0..kmax (kmax <= n/2; -1 = n/2), janela de Hann
    // simétrica (np.hanning). Entrada int16 convertida na hora:
    //   x[i] = (in[i*stride] - offset) * scale
    // Usa o buffer interno (não reentrante). Limitar kmax economiza memória
    // de quem chama (ex.: corrente só precisa até ~600 Hz).
    void hann_power(const int16_t* in, int stride, int n, float offset, float scale,
                    float* p, int kmax = -1);
    void hann_power(const float* x, int n, float* p);   // versão float (testes)

    // soma de w^2 da Hann de n pontos (normalização)
    static double hann_sumsq(int n);

    std::size_t bytes() const;

private:
    void twiddle(int i, float& c, float& s) const;   // exp(-j*2*pi*i/maxN) = c - j s
    void cfft(float* z, int m);                      // FFT complexa in-place, m pontos
    void window_into_buf(int n);                     // aplica Hann em buf_ (já preenchido)
    void split_power(int n, float* p, int kmax);
    int maxN_ = 0;
    int q_ = 0;            // maxN/4
    float* cos_ = nullptr; // cos(2*pi*i/maxN), i = 0..q
    float* buf_ = nullptr; // 2*(maxN/2) floats
    float* win_ = nullptr; // janela de Hann de kWinA pontos (ou cache do último n, legado)
    float* winB_ = nullptr;// janela de Hann de kWinB pontos
    int winN_ = 0;
    int winCap_ = 0;
    static constexpr int kWinCache = 2048;   // kWinA
    static constexpr int kWinB = 1024;
};
