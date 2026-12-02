#include "rfft.hpp"

#include "feat_opts.h"

#include <cmath>
#include <cstdlib>

#ifdef ESP_PLATFORM
#include "esp_heap_caps.h"
static void* alloc_f(std::size_t n) { return heap_caps_malloc(n * sizeof(float), MALLOC_CAP_8BIT | MALLOC_CAP_INTERNAL); }
#else
static void* alloc_f(std::size_t n) { return std::malloc(n * sizeof(float)); }
#endif

bool RealFFT::init(int maxN) {
    maxN_ = maxN;
    q_ = maxN / 4;
    cos_ = static_cast<float*>(alloc_f(q_ + 1));
    buf_ = static_cast<float*>(alloc_f(maxN));       // maxN/2 complexos
    winCap_ = maxN < kWinCache ? maxN : kWinCache;
    win_ = static_cast<float*>(alloc_f(winCap_));
    if (!cos_ || !buf_ || !win_) return false;
    for (int i = 0; i <= q_; ++i) cos_[i] = (float)std::cos(2.0 * M_PI * i / maxN);
    winN_ = 0;
#if !FEAT_LEGACY
    // tabelas fixas (calculadas uma vez, em double, como np.hanning)
    auto fill = [](float* w, int n) {
        for (int i = 0; i < n; ++i) w[i] = (float)(0.5 - 0.5 * std::cos(2.0 * M_PI * i / (n - 1)));
    };
    if (winCap_ == kWinCache) { fill(win_, kWinCache); winN_ = kWinCache; }
    if (maxN >= kWinB) {
        winB_ = static_cast<float*>(alloc_f(kWinB));
        if (!winB_) return false;
        fill(winB_, kWinB);
    }
#endif
    return true;
}

void RealFFT::deinit() {
    std::free(cos_); std::free(buf_); std::free(win_); std::free(winB_);
    cos_ = buf_ = win_ = winB_ = nullptr;
}

std::size_t RealFFT::bytes() const {
    return sizeof(float) * (q_ + 1 + (std::size_t)maxN_ + winCap_ + (winB_ ? kWinB : 0));
}

void RealFFT::twiddle(int i, float& c, float& s) const {
    // ângulo 2*pi*i/maxN em [0, pi]
    if (i <= q_) { c = cos_[i]; s = cos_[q_ - i]; }
    else         { c = -cos_[2 * q_ - i]; s = cos_[i - q_]; }
}

void RealFFT::cfft(float* z, int m) {
    // reversão de bits
    for (int i = 1, j = 0; i < m; ++i) {
        int bit = m >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) {
            float tr = z[2 * i], ti = z[2 * i + 1];
            z[2 * i] = z[2 * j]; z[2 * i + 1] = z[2 * j + 1];
            z[2 * j] = tr; z[2 * j + 1] = ti;
        }
    }
    // borboletas radix-2 (DIT)
    for (int len = 2; len <= m; len <<= 1) {
        int half = len >> 1;
        int step = maxN_ / len;          // exp(-j2πk/len) = tabela[k*maxN/len]
        for (int k = 0; k < half; ++k) {
            float c, s;
            twiddle(k * step, c, s);     // w = c - j s
            for (int b = 0; b < m; b += len) {
                float* u = z + 2 * (b + k);
                float* v = z + 2 * (b + k + half);
                float vr = v[0] * c + v[1] * s;
                float vi = v[1] * c - v[0] * s;
                v[0] = u[0] - vr; v[1] = u[1] - vi;
                u[0] += vr;       u[1] += vi;
            }
        }
    }
}

double RealFFT::hann_sumsq(int n) {
    double s = 0;
    for (int i = 0; i < n; ++i) {
        double w = 0.5 - 0.5 * std::cos(2.0 * M_PI * i / (n - 1));
        s += w * w;
    }
    return s;
}

void RealFFT::window_into_buf(int n) {
#if FEAT_LEGACY
    // original: uma tabela (recalculada em double quando n muda); 8192 na hora, em double
    const bool cached = n <= winCap_;
    if (cached && n != winN_) {   // np.hanning(n): 0.5 - 0.5 cos(2 pi i / (n-1))
        for (int i = 0; i < n; ++i) win_[i] = (float)(0.5 - 0.5 * std::cos(2.0 * M_PI * i / (n - 1)));
        winN_ = n;
    }
    for (int i = 0; i < n; ++i)
        buf_[i] *= cached ? win_[i] : (float)(0.5 - 0.5 * std::cos(2.0 * M_PI * i / (n - 1)));
#else
    const float* w = (n == kWinCache && winN_ == kWinCache) ? win_ : (n == kWinB && winB_) ? winB_ : nullptr;
    if (w) {
        for (int i = 0; i < n; ++i) buf_[i] *= w[i];
        return;
    }
    // outros tamanhos (corrente, 8192): precisão simples, FPU
    const float k = 2.0f * (float)M_PI / (float)(n - 1);
    for (int i = 0; i < n; ++i) buf_[i] *= 0.5f - 0.5f * std::cos(k * (float)i);
#endif
}

void RealFFT::hann_power(const float* x, int n, float* p) {
    for (int i = 0; i < n; ++i) buf_[i] = x[i];   // intercalado: z[m] = x[2m] + j x[2m+1]
    window_into_buf(n);
    cfft(buf_, n / 2);
    split_power(n, p, n / 2);
}

void RealFFT::hann_power(const int16_t* in, int stride, int n, float offset, float scale,
                         float* p, int kmax) {
    for (int i = 0; i < n; ++i) buf_[i] = ((float)in[i * stride] - offset) * scale;
    window_into_buf(n);
    cfft(buf_, n / 2);
    split_power(n, p, (kmax < 0 || kmax > n / 2) ? n / 2 : kmax);
}

void RealFFT::split_power(int n, float* p, int kmax) {
    // X[k] = E + W_n^k O,  E = (Z[k] + Z*[m-k])/2,  O = (Z[k] - Z*[m-k])/(2j)
    const int m = n / 2;
    const int step = maxN_ / n;
    for (int k = 0; k <= kmax; ++k) {
        int a = (k == m) ? 0 : k;
        int b = (k == 0) ? 0 : m - k;
        float zr = buf_[2 * a], zi = buf_[2 * a + 1];
        float wr = buf_[2 * b], wi = -buf_[2 * b + 1];          // conj(Z[m-k])
        float er = 0.5f * (zr + wr), ei = 0.5f * (zi + wi);
        float dr = 0.5f * (zr - wr), di = 0.5f * (zi - wi);
        float orr = di, oi = -dr;                                // O = d / j
        float c, s;
        if (k < m) twiddle(k * step, c, s);
        else { c = -1.0f; s = 0.0f; }                            // k = m: exp(-j*pi)
        float xr = er + (orr * c + oi * s);
        float xi = ei + (oi * c - orr * s);
        p[k] = xr * xr + xi * xi;
    }
}
