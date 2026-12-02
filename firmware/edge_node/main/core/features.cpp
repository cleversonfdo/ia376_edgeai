#include "features.hpp"

#include <cmath>
#include <cstdlib>
#include <cstring>

#include "node_config.h"

#ifdef ESP_PLATFORM
#include "esp_heap_caps.h"
#include "esp_timer.h"
static void* xalloc(std::size_t b) { return heap_caps_malloc(b, MALLOC_CAP_8BIT | MALLOC_CAP_INTERNAL); }
static inline int64_t now_us() { return esp_timer_get_time(); }
#else
#include <chrono>
static void* xalloc(std::size_t b) { return std::malloc(b); }
static inline int64_t now_us() {
    return std::chrono::duration_cast<std::chrono::microseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}
#endif

namespace feat {

const char* const NAMES[N_FEATURES] = {
    "acc_rms_x", "acc_rms_y", "acc_rms_z", "vel_rms_x", "vel_rms_y", "vel_rms_z",
    "kurt_x", "kurt_y", "kurt_z", "crest_x",
    "v05x_x", "v1x_x", "v2x_x", "v3x_x", "v1x_y", "v2x_y", "v1x_z", "v2x_z", "fr_hz",
    "i_rms", "fe_hz", "i_thd", "ecc_sb_db", "bb_sb_db",
    "aud_dbfs", "aud_b125", "aud_b250", "aud_b500", "aud_b1k", "aud_b2k", "aud_b4k",
};

namespace {
constexpr double HANN_ENBW = 1.5;
constexpr double PI = 3.14159265358979323846;
double C2_VIB, C2_CUR, C2_AUD;   // 2 / (N * soma(w^2))

// Acesso a um "vetor" de RMS^2 por função, para usar a mesma tone_rms com
// espectros armazenados de formas diferentes.
template <typename Get>
float tone_rms(Get r2, int len, double f0, double df, int search = 2, int lobe = 2) {
    int k0 = (int)std::nearbyint(f0 / df);           // round-half-even, como o Python
    int lo = k0 - search < 1 ? 1 : k0 - search;
    int hi = k0 + search > len - 1 ? len - 1 : k0 + search;
    if (lo >= hi) return 0.0f;
    int k = lo;
    double best = r2(lo);
    for (int i = lo + 1; i <= hi; ++i) { double v = r2(i); if (v > best) { best = v; k = i; } }
    if (lobe == 0) return (float)std::sqrt(r2(k) * HANN_ENBW);
    int a = k - lobe < 1 ? 1 : k - lobe;
    int b = k + lobe + 1 > len ? len : k + lobe + 1;
    double s = 0;
    for (int i = a; i < b; ++i) s += r2(i);
    return (float)std::sqrt(s);
}

template <typename Get>
double peak_interp(Get p, int k, int len) {
    if (k <= 0 || k >= len - 1) return k;
    double a = std::log(p(k - 1) + 1e-30), b = std::log(p(k) + 1e-30), c = std::log(p(k + 1) + 1e-30);
    double d = a - 2 * b + c;
    return k + (d != 0 ? 0.5 * (a - c) / d : 0.0);
}
}  // namespace

bool Extractor::init() {
    if (!fft_.init(cfg::N_FFT_CUR)) return false;
    pvib_ = (float*)xalloc(sizeof(float) * 3 * VIB_BINS);
    pcur_ = (float*)xalloc(sizeof(float) * CUR_BINS);
    paud_ = (float*)xalloc(sizeof(float) * AUD_BINS);
    tmp_  = (float*)xalloc(sizeof(float) * VIB_BINS);
    abuf_ = (int16_t*)xalloc(sizeof(int16_t) * cfg::N_FFT_AUD);
    if (!pvib_ || !pcur_ || !paud_ || !tmp_ || !abuf_) return false;
    C2_VIB = 2.0 / (cfg::N_FFT_VIB * RealFFT::hann_sumsq(cfg::N_FFT_VIB));
    C2_CUR = 2.0 / (cfg::N_FFT_CUR * RealFFT::hann_sumsq(cfg::N_FFT_CUR));
    C2_AUD = 2.0 / (cfg::N_FFT_AUD * RealFFT::hann_sumsq(cfg::N_FFT_AUD));
    audio_begin();
    return true;
}

// ------------------------------------------------------------------ áudio
void Extractor::audio_begin() {
    std::memset(paud_, 0, sizeof(float) * AUD_BINS);
    aCount_ = aFill_ = aSeg_ = 0;
    aSum_ = aSumSq_ = 0;
    audio_us = 0;
}

void Extractor::audio_segment() {
    int64_t t0 = now_us();
    fft_.hann_power(abuf_, 1, cfg::N_FFT_AUD, 0.0f, 1.0f / 32768.0f, tmp_);
    for (int k = 0; k < AUD_BINS; ++k) paud_[k] += tmp_[k];
    ++aSeg_;
    std::memmove(abuf_, abuf_ + cfg::N_FFT_AUD / 2, sizeof(int16_t) * cfg::N_FFT_AUD / 2);
    aFill_ = cfg::N_FFT_AUD / 2;
    audio_us += (uint32_t)(now_us() - t0);
}

void Extractor::audio_push(const int16_t* s, int n) {
    for (int i = 0; i < n; ++i) {
#if FEAT_LEGACY
        double x = s[i] / 32768.0;
        aSum_ += x;
        aSumSq_ += x * x;
#else
        const int32_t v = s[i];
        aSum_ += v;
        aSumSq_ += v * v;                 // <= 2^30 por amostra: soma exata em int64
#endif
        abuf_[aFill_++] = s[i];
        ++aCount_;
        if (aFill_ == cfg::N_FFT_AUD) audio_segment();
    }
}

void Extractor::audio_finish(Result& r) {
    const double df = (double)cfg::FS_AUD / cfg::N_FFT_AUD;
    const double nseg = aSeg_ > 0 ? aSeg_ : 1;
#if FEAT_LEGACY
    double mean = aCount_ ? aSum_ / aCount_ : 0;
    double var = aCount_ ? aSumSq_ / aCount_ - mean * mean : 0;
#else
    const double sc = 1.0 / 32768.0;
    double mean = aCount_ ? (double)aSum_ / aCount_ * sc : 0;
    double var = aCount_ ? (double)aSumSq_ / aCount_ * sc * sc - mean * mean : 0;
#endif
    double rms = std::sqrt(var > 0 ? var : 0);
    r.v[AUD_DBFS] = (float)(20 * std::log10(rms * std::sqrt(2.0) + 1e-12));
    for (int b = 0; b < 6; ++b) {
        double fc = cfg::AUD_BANDS_HZ[b];
        double flo = fc / std::sqrt(2.0), fhi = fc * std::sqrt(2.0);
#if FEAT_LEGACY
        double e = 0;
        for (int k = 0; k < AUD_BINS; ++k) {
            double f = k * df;
            if (f >= flo && f < fhi) e += paud_[k] / nseg * C2_AUD;
        }
#else
        // mesmas raias (f = k*df em [flo, fhi)), soma em float, escala uma vez
        int k0 = (int)std::ceil(flo / df), k1 = (int)std::ceil(fhi / df);
        if (k0 * df < flo) ++k0;
        if (k1 > AUD_BINS) k1 = AUD_BINS;
        float acc = 0;
        for (int k = k0; k < k1; ++k) acc += paud_[k];
        double e = acc / nseg * C2_AUD;
#endif
        r.v[AUD_B125 + b] = (float)(10 * std::log10(2 * e + 1e-12));
    }
}

// --------------------------------------------------------------- corrente
void Extractor::current(const int16_t* cur, double sum, double sumsq, int n, Result& r) {
    const double lsb = cfg::ADC_VREF / (double)(1 << cfg::ADC_BITS);
    const double mean_c = sum / n;
    double var_c = sumsq / n - mean_c * mean_c;
    const double i_rms = std::sqrt(var_c > 0 ? var_c : 0) * lsb * cfg::CUR_A_PER_V;
    r.v[I_RMS] = (float)i_rms;
    r.v[FE_HZ] = 0; r.v[I_THD] = 0;
    curOk_ = false;
    if (i_rms < cfg::RUNNING_I_MIN_A) return;

    fft_.hann_power(cur, 1, cfg::N_FFT_CUR, (float)mean_c, (float)(lsb * cfg::CUR_A_PER_V),
                    pcur_, CUR_BINS - 1);
    const double df = (double)cfg::FS_CUR / cfg::N_FFT_CUR;
    const int kmin = (int)(20 / df), kmax = (int)(80 / df);     // [kmin, kmax)
    int k = kmin;
    for (int i = kmin + 1; i < kmax; ++i) if (pcur_[i] > pcur_[k]) k = i;
    auto p = [&](int i) { return (double)pcur_[i]; };
    const double fe = peak_interp(p, k, CUR_BINS) * df;
    auto r2 = [&](int i) { return i < CUR_BINS ? pcur_[i] * C2_CUR : 0.0; };
    const int len = cfg::N_FFT_CUR / 2 + 1;
    a1_ = tone_rms(r2, len, fe, df);
    float a3 = tone_rms(r2, len, 3 * fe, df), a5 = tone_rms(r2, len, 5 * fe, df);
    r.v[FE_HZ] = (float)fe;
    r.v[I_THD] = (float)(std::sqrt((double)a3 * a3 + (double)a5 * a5) / (a1_ + 1e-12));
    curOk_ = true;
}

// --------------------------------------------------------------- vibração
void Extractor::vibration(const int16_t* vib, float fe, Result& r) {
    const int n = cfg::N_VIB, nfft = cfg::N_FFT_VIB, hop = nfft / 2;
    const int nseg = (n - nfft) / hop + 1;
    const double df = (double)cfg::FS_VIB / nfft;
    const double lsb = cfg::VIB_LSB_G;
    const double gk = (cfg::G * 1e3) * (cfg::G * 1e3);

    for (int ax = 0; ax < 3; ++ax) {
        int64_t t0 = now_us();
#if FEAT_LEGACY
        // estatísticas no tempo (duas passadas, em double)
        double s = 0;
        for (int i = 0; i < n; ++i) s += vib[3 * i + ax];
        const double mean_c = s / n;
        double m2 = 0, m4 = 0, mx = 0;
        for (int i = 0; i < n; ++i) {
            double x = (vib[3 * i + ax] - mean_c) * lsb;
            double x2 = x * x;
            m2 += x2; m4 += x2 * x2;
            if (std::fabs(x) > mx) mx = std::fabs(x);
        }
        m2 /= n; m4 /= n;
#else
        // estatísticas no tempo em inteiros (exatas): somas de potências de
        // d = x - c, com c = média arredondada; momentos centrais em double
        // só no fim (~20 operações em vez de ~6 por amostra).
        int32_t s = 0;
        for (int i = 0; i < n; ++i) s += vib[3 * i + ax];
        const double mean_c = (double)s / n;
        const int32_t c0 = (int32_t)std::lround(mean_c);
        int64_t S1 = 0, S2 = 0, S3 = 0, S4 = 0;
        int32_t dmin = 0, dmax = 0;
        for (int i = 0; i < n; ++i) {
            const int32_t d = vib[3 * i + ax] - c0;          // |d| < 2^16
            const int64_t d2 = (int64_t)d * d;
            S1 += d; S2 += d2; S3 += d2 * d; S4 += d2 * d2;
            if (d < dmin) dmin = d;
            if (d > dmax) dmax = d;
        }
        const double mu = (double)S1 / n;                    // = mean_c - c0, |mu| <= 0,5
        const double e2 = (double)S2 / n, e3 = (double)S3 / n, e4 = (double)S4 / n;
        const double mu2 = mu * mu;
        double m2 = (e2 - mu2) * lsb * lsb;
        double m4 = (e4 - 4 * mu * e3 + 6 * mu2 * e2 - 3 * mu2 * mu2) * (lsb * lsb) * (lsb * lsb);
        if (m2 < 0) m2 = 0;
        const double mx = std::fmax(std::fabs(dmax - mu), std::fabs(dmin - mu)) * lsb;
#endif
        const double rms = std::sqrt(m2);
        r.v[ACC_RMS_X + ax] = (float)rms;
        r.v[KURT_X + ax] = (float)(m4 / (m2 * m2 + 1e-30));
        if (ax == 0) r.v[CREST_X] = (float)(mx / (rms + 1e-12));
        int64_t t1 = now_us();
        prof.vib_time += (uint32_t)(t1 - t0);

        // Welch: média de |X|^2
        float* p = pvib_ + ax * VIB_BINS;
        std::memset(p, 0, sizeof(float) * VIB_BINS);
        for (int sgi = 0; sgi < nseg; ++sgi) {
            fft_.hann_power(vib + 3 * (sgi * hop) + ax, 3, nfft, (float)mean_c, (float)lsb, tmp_);
            for (int k = 0; k < VIB_BINS; ++k) p[k] += tmp_[k];
        }
        for (int k = 0; k < VIB_BINS; ++k) p[k] /= nseg;
        int64_t t2 = now_us();
        prof.vib_fft += (uint32_t)(t2 - t1);

#if FEAT_LEGACY
        double v2 = 0;
        for (int k = 0; k < VIB_BINS; ++k) {
            double f = k * df;
            if (f >= cfg::VEL_BAND_LO && f <= cfg::VEL_BAND_HI)
                v2 += p[k] * C2_VIB * gk / ((2 * PI * f) * (2 * PI * f));
        }
#else
        // integração para velocidade: soma de p[k]/k^2 em float, constantes no fim
        int k0 = (int)std::ceil(cfg::VEL_BAND_LO / df), k1 = (int)std::floor(cfg::VEL_BAND_HI / df);
        if (k0 < 1) k0 = 1;
        if (k1 > VIB_BINS - 1) k1 = VIB_BINS - 1;
        float acc = 0;
        for (int k = k0; k <= k1; ++k) acc += p[k] / (float)(k * k);
        const double v2 = acc * C2_VIB * gk / ((2 * PI * df) * (2 * PI * df));
#endif
        r.v[VEL_RMS_X + ax] = (float)std::sqrt(v2);
        prof.vib_spec += (uint32_t)(now_us() - t2);
    }

    // rotação: pico radial (x+y) em [0,94; 1,0]·fe/(P/2)
    const int64_t t3 = now_us();
    double fr = 0;
    if (fe > 0) {
        const double fsync = fe / (cfg::POLES / 2);
        const int kmin = (int)(0.94 * fsync / df);
        const int kmax = (int)std::ceil(1.0 * fsync / df);
        auto prad = [&](int i) { return (double)pvib_[i] + (double)pvib_[VIB_BINS + i]; };
        int k = kmin;
        for (int i = kmin + 1; i <= kmax && i < VIB_BINS; ++i) if (prad(i) > prad(k)) k = i;
        fr = peak_interp(prad, k, VIB_BINS) * df;
    }
    r.v[FR_HZ] = (float)fr;

    struct T { int idx; double mult; int ax; };
    static const T tones[] = {{V05X_X, 0.5, 0}, {V1X_X, 1, 0}, {V2X_X, 2, 0}, {V3X_X, 3, 0},
                              {V1X_Y, 1, 1}, {V2X_Y, 2, 1}, {V1X_Z, 1, 2}, {V2X_Z, 2, 2}};
    for (const T& t : tones) {
        const float* p = pvib_ + t.ax * VIB_BINS;
        auto vel2 = [&](int i) {
            double f = i * df;
            if (f < cfg::VEL_BAND_LO || f > cfg::VEL_BAND_HI) return 0.0;
            return p[i] * C2_VIB * gk / ((2 * PI * f) * (2 * PI * f));
        };
        r.v[t.idx] = fr > 0 ? tone_rms(vel2, VIB_BINS, t.mult * fr, df) : 0.0f;
    }
    prof.vib_spec += (uint32_t)(now_us() - t3);
}

void Extractor::sidebands(Result& r) {
    const double fr = r.v[FR_HZ], fe = r.v[FE_HZ];
    if (!curOk_ || fr <= 0) { r.v[ECC_SB_DB] = -100; r.v[BB_SB_DB] = -100; return; }
    const double df = (double)cfg::FS_CUR / cfg::N_FFT_CUR;
    const int len = cfg::N_FFT_CUR / 2 + 1;
    auto r2 = [&](int i) { return i < CUR_BINS ? pcur_[i] * C2_CUR : 0.0; };
    double s = 1 - fr * (cfg::POLES / 2) / fe;
    if (s < 1e-3) s = 1e-3;
    auto sb = [&](double f0) { return (double)tone_rms(r2, len, f0, df, 1, 0); };
    auto db = [&](double a) { return (float)(20 * std::log10(a / (a1_ + 1e-12) + 1e-12)); };
    double ecc = std::fmax(sb(fe - fr), sb(fe + fr));
    double bb = std::fmax(sb((1 - 2 * s) * fe), sb((1 + 2 * s) * fe));
    r.v[ECC_SB_DB] = db(ecc);
    r.v[BB_SB_DB] = db(bb);
}

void Extractor::compute(const int16_t* vib, const int16_t* cur, double cur_sum, double cur_sumsq,
                        int n_cur, Result& r) {
    prof = {};
    int64_t t0 = now_us();
    current(cur, cur_sum, cur_sumsq, n_cur, r);
    int64_t t1 = now_us();
    prof.cur = (uint32_t)(t1 - t0);
    r.running = r.v[I_RMS] >= cfg::RUNNING_I_MIN_A;
    vibration(vib, r.running ? r.v[FE_HZ] : 0.0f, r);
    int64_t t2 = now_us();
    sidebands(r);
    int64_t t3 = now_us();
    prof.sb = (uint32_t)(t3 - t2);
    audio_finish(r);
    prof.aud_fin = (uint32_t)(now_us() - t3);
}

}  // namespace feat
