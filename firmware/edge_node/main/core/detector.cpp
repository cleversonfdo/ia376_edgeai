#include "detector.hpp"

#include <cmath>

namespace det {

uint8_t iso_zone(float v) {
    // np.searchsorted(..., side="right"): quantos limites são <= v
    uint8_t z = 0;
    for (float lim : cfg::ISO_ZONES) if (lim <= v) ++z;
    return z;
}

Output Detector::update(const feat::Result& f) {
    double x[N_MON];
    for (int i = 0; i < N_MON; ++i) x[i] = f.v[MONITORED[i]];
    float vmax = std::fmax(f.v[feat::VEL_RMS_X], std::fmax(f.v[feat::VEL_RMS_Y], f.v[feat::VEL_RMS_Z]));
    Output o{PARADO, iso_zone(vmax), 0.0f, (uint8_t)MONITORED[0], (uint8_t)persist_};

    if (!f.running) {               // contexto: motor parado
        has_ema_ = false;
        persist_ = 0;
        release_ = 0;
        o.persist = 0;
        return o;
    }
    if (n_ < baseline_cycles) {     // Welford
        ++n_;
        for (int i = 0; i < N_MON; ++i) {
            double d = x[i] - mean_[i];
            mean_[i] += d / n_;
            m2_[i] += d * (x[i] - mean_[i]);
        }
        o.state = APRENDENDO;
        return o;
    }
    if (!has_ema_) { for (int i = 0; i < N_MON; ++i) ema_[i] = x[i]; has_ema_ = true; }
    else for (int i = 0; i < N_MON; ++i) ema_[i] = alpha * x[i] + (1 - alpha) * ema_[i];

    double zmax = -1, zraw = 0; int karg = 0;
    double sd[N_MON];
    const int dof = n_ - 1 > 1 ? n_ - 1 : 1;
    for (int i = 0; i < N_MON; ++i) {
        sd[i] = std::sqrt(m2_[i] / dof);
        double floor = 0.02 * std::fabs(mean_[i]) + 1e-6;
        if (sd[i] < floor) sd[i] = floor;
        double z = std::fabs((ema_[i] - mean_[i]) / sd[i]);
        if (z > zmax) { zmax = z; karg = i; }
        const double zs = (x[i] - mean_[i]) / sd[i];
        zraw_[i] = (float)zs;
        const double zr = std::fabs(zs);
        if (zr > zraw) zraw = zr;
    }
    // liberação do alarme: a EMA ainda lembra a falha, mas os dados já voltaram
    if (release_n > 0 && persist_ >= persist_n) {
        release_ = zraw <= z_limit ? release_ + 1 : 0;
        if (release_ >= release_n) {
            for (int i = 0; i < N_MON; ++i) ema_[i] = x[i];
            zmax = -1;
            for (int i = 0; i < N_MON; ++i) {
                double z = std::fabs((x[i] - mean_[i]) / sd[i]);
                if (z > zmax) { zmax = z; karg = i; }
            }
            release_ = 0;
        }
    } else {
        release_ = 0;
    }
    persist_ = zmax > z_limit ? persist_ + 1 : 0;
    if (persist_ > 255) persist_ = 255;
    o.z_max = (float)zmax;
    o.z_arg = (uint8_t)MONITORED[karg];
    o.persist = (uint8_t)persist_;
    if (persist_ >= persist_n || o.iso_zone == 3) o.state = ALARME;
    else if (persist_ > 0) o.state = SUSPEITO;
    else o.state = NORMAL;
    return o;
}

}  // namespace det
