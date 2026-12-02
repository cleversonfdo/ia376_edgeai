// Nó L1 — IA376 "a borda filtra, o fog compara"
//
// Ciclo: pede 2 s ao barramento de sensor (o áudio é processado em fluxo
// durante a aquisição) -> features -> detector (EMA + z-score + persistência
// + ISO 20816) -> modelo int8 (opcional) -> publica 168 B por MQTT.
// Context-awareness: com o motor parado o ciclo fica mais longo.
#include <cinttypes>
#include <cstdio>
#include <cstring>

#include "detector.hpp"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "features.hpp"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "ml_model.hpp"
#include "net.hpp"
#include "node_config.h"
#include "nvs_flash.h"
#include "payload.hpp"
#include "sdkconfig.h"
#include "sensor_link.hpp"

static const char* TAG = "edge";
static RemoteConfig s_rc;

static void apply_config(det::Detector& d, int& cycle_s) {
    if (!s_rc.pending.exchange(false)) return;
    if (s_rc.z_limit > 0) d.z_limit = s_rc.z_limit;
    if (s_rc.persist_n > 0) d.persist_n = s_rc.persist_n;
    if (s_rc.ema_alpha > 0 && s_rc.ema_alpha <= 1) d.alpha = s_rc.ema_alpha;
    if (s_rc.cycle_s > 0) cycle_s = s_rc.cycle_s;
    if (s_rc.release_n >= 0) d.release_n = s_rc.release_n;
    if (s_rc.reset_baseline) d.reset_baseline();
    ESP_LOGW(TAG, "config: z=%.2f n=%d a=%.2f lib=%d ciclo=%d s%s", d.z_limit, d.persist_n, d.alpha,
             d.release_n, cycle_s, s_rc.reset_baseline ? " (nova linha de base)" : "");
}

static void publish_status(uint32_t cycles, float cpu_load, uint32_t link_err, uint32_t win_fail,
                           bool has_model, uint32_t t_feat_us, const feat::Extractor& ex) {
    char js[512];
    int n = std::snprintf(js, sizeof js,
        "{\"online\":true,\"fw\":\"edge_node\",\"target\":\"%s\",\"heap\":%u,\"heap_min\":%u,"
        "\"rssi\":%d,\"uptime_s\":%" PRId64 ",\"cycles\":%" PRIu32 ",\"cpu_load\":%.4f,"
        "\"crc_err\":%" PRIu32 ",\"win_fail\":%" PRIu32 ",\"model\":%d,"
        "\"feat_impl\":\"%s\",\"p_total\":%" PRIu32 ",\"p_audio_fluxo\":%" PRIu32 ",\"p_corrente\":%" PRIu32
        ",\"p_vib_tempo\":%" PRIu32 ",\"p_vib_fft\":%" PRIu32 ",\"p_vib_espectro\":%" PRIu32
        ",\"p_bandas\":%" PRIu32 ",\"p_audio_fim\":%" PRIu32 "}",
        CONFIG_IDF_TARGET, (unsigned)esp_get_free_heap_size(), (unsigned)esp_get_minimum_free_heap_size(),
        net::rssi(), esp_timer_get_time() / 1000000, cycles, cpu_load, link_err, win_fail,
        has_model ? 1 : 0, FEAT_LEGACY ? "legado" : "otimizado", t_feat_us, ex.audio_us, ex.prof.cur,
        ex.prof.vib_time, ex.prof.vib_fft, ex.prof.vib_spec, ex.prof.sb, ex.prof.aud_fin);
    if (n < 0 || n >= (int)sizeof js) return;
    net::publish("status", js, n, 1, true);
}

// O ciclo roda numa tarefa fixa no núcleo 1. O driver da UART instala a
// interrupção no núcleo que chama uart_driver_install(), então o barramento
// de sensor fica longe do Wi-Fi (núcleo 0): a 2 Mbaud a FIFO de 128 B enche
// em 0,64 ms e qualquer atraso da interrupção perde bytes.
#if CONFIG_FREERTOS_UNICORE
static constexpr BaseType_t EDGE_CORE = 0;
#else
static constexpr BaseType_t EDGE_CORE = 1;
#endif

static void edge_task(void*);

extern "C" void app_main(void) {
    esp_err_t e = nvs_flash_init();
    if (e == ESP_ERR_NVS_NO_FREE_PAGES || e == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        nvs_flash_init();
    }
    xTaskCreatePinnedToCore(edge_task, "edge", 12288, nullptr, 5, nullptr, EDGE_CORE);
}

static void edge_task(void*) {
    const size_t heap0 = esp_get_free_heap_size();

    // buffers da janela (memória interna: comparação justa entre ESP32 e S3)
    Window w;
    w.vib = (int16_t*)heap_caps_malloc(sizeof(int16_t) * 3 * cfg::N_VIB, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    w.cur = (int16_t*)heap_caps_malloc(sizeof(int16_t) * cfg::N_FFT_CUR, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    static feat::Extractor ex;
    if (!w.vib || !w.cur || !ex.init()) {
        ESP_LOGE(TAG, "memória insuficiente");
        abort();
    }
    ESP_LOGW(TAG, "DSP: %u B alocados; extração %s", (unsigned)(heap0 - esp_get_free_heap_size()),
             FEAT_LEGACY ? "LEGADA (double)" : "otimizada");

    static SensorLink link;
    if (!link.init()) { ESP_LOGE(TAG, "barramento de sensor"); abort(); }
    const bool has_model = ml::init();
    net::start(&s_rc);

    static det::Detector dt;
    int cycle_s = CONFIG_EDGE_CYCLE_S;
    uint8_t prev_state = det::PARADO;
    uint32_t cycles = 0, win_fail = 0;
    float cpu_load = 0;
    static FeaturePayload pl;

    while (true) {
        const int64_t t_cycle = esp_timer_get_time();
        apply_config(dt, cycle_s);

        if (!link.acquire(w, ex, 5000)) {
            ++win_fail;
            ESP_LOGW(TAG, "janela falhou (%d/%d/%d de %d/%d/%d)", w.n_vib, w.n_cur, w.n_aud,
                     w.exp_vib, w.exp_cur, w.exp_aud);
            vTaskDelay(pdMS_TO_TICKS(1000));
            continue;
        }

        // ---- processamento na borda
        int64_t t0 = esp_timer_get_time();
        feat::Result r;
        ex.compute(w.vib, w.cur, w.cur_sum, w.cur_sumsq, w.n_cur, r);
        det::Output o = dt.update(r);
        const uint32_t t_feat_us = (uint32_t)(esp_timer_get_time() - t0) + ex.audio_us;
        float ml_score = 0;
        uint32_t t_infer_us = 0;
        // classificador: só depois da linha de base (a entrada é o desvio dela).
        // Papéis: o detector decide SE há falha; o modelo diz QUAL. A inferência
        // roda em toda janela (mede t_infer), mas a classe só é publicada com o
        // detector em SUSPEITO/ALARME — no normal, desvios pequenos (z 2,5–5)
        // ainda confundem o modelo (37 janelas normais da M1 viravam desalinhamento).
        const bool ml_ok = has_model && r.running && o.state >= det::NORMAL;
        uint8_t ml_class = ml_ok ? ml::infer(r, dt.zraw(), &ml_score, &t_infer_us) : 255;
        if (ml_ok && o.state < det::SUSPEITO) { ml_class = 0; ml_score = 1.0f; }

        // ---- carimbos de tempo no relógio do PC (enviado no WIN_START)
        const int64_t now = esp_timer_get_time();
        const uint64_t t_acq_end = w.t_epoch_ms + (uint64_t)((w.t_local_end_us - w.t_local_start_us) / 1000);
        pl.ver = 1;
        pl.state = o.state;
        pl.iso_zone = o.iso_zone;
        pl.n_feat = feat::N_FEATURES;
        pl.win_id = w.win_id;
        pl.t_acq_end_ms = t_acq_end;
        pl.t_pub_ms = t_acq_end + (uint64_t)((now - w.t_local_end_us) / 1000);
        pl.t_feat_us = t_feat_us;
        pl.t_infer_us = t_infer_us;
        pl.z_max = o.z_max;
        pl.z_arg = o.z_arg;
        pl.persist = o.persist;
        pl.ml_class = ml_class;
        pl.reserved = 0;
        pl.ml_score = ml_score;
        std::memcpy(pl.features, r.v, sizeof pl.features);
        net::publish("features", &pl, sizeof pl, 0, false);

        if (o.state == det::ALARME && prev_state != det::ALARME) {
            char js[160];
            int n = std::snprintf(js, sizeof js,
                "{\"win_id\":%" PRIu32 ",\"z\":%.2f,\"feat\":\"%s\",\"zone\":\"%c\",\"t\":%" PRIu64 "}",
                w.win_id, o.z_max, feat::NAMES[o.z_arg], "ABCD"[o.iso_zone], t_acq_end);
            net::publish("alert", js, n, 1, false);
        }
        prev_state = o.state;

        // ---- carga de CPU do processamento (sem contar a espera pela janela)
        const int period_s = r.running ? cycle_s : CONFIG_EDGE_IDLE_CYCLE_S;
        cpu_load = (t_feat_us + t_infer_us) / (period_s * 1e6f);
        if (++cycles % 12 == 1)
            publish_status(cycles, cpu_load, link.crc_errors(), win_fail, has_model, t_feat_us, ex);

        ESP_LOGI(TAG, "win %" PRIu32 " st=%d zona=%c z=%.2f (%s) feat=%" PRIu32 "us inf=%" PRIu32 "us",
                 w.win_id, o.state, "ABCD"[o.iso_zone], o.z_max, feat::NAMES[o.z_arg], t_feat_us, t_infer_us);

        if (cycles % 12 == 2) {   // perfil da extração (µs) no log; vai também no status (retido)
            const auto& p = ex.prof;
            ESP_LOGW(TAG, "perfil%s: total=%" PRIu32 " audio_fluxo=%" PRIu32 " corrente=%" PRIu32
                     " vib_tempo=%" PRIu32 " vib_fft=%" PRIu32 " vib_espectro=%" PRIu32 " bandas=%" PRIu32
                     " audio_fim=%" PRIu32, FEAT_LEGACY ? "(legado)" : "", t_feat_us, ex.audio_us, p.cur,
                     p.vib_time, p.vib_fft, p.vib_spec, p.sb, p.aud_fin);
        }

        const int64_t elapsed = esp_timer_get_time() - t_cycle;
        const int64_t wait_us = (int64_t)period_s * 1000000 - elapsed;
        if (wait_us > 0) vTaskDelay(pdMS_TO_TICKS(wait_us / 1000));
    }
}
