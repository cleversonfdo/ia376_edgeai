// Wi-Fi (STA) + MQTT: publicação de features/alertas/status e recepção da
// configuração retida enviada pelo fog (ia376/<m>/config).
#pragma once
#include <atomic>
#include <cstddef>
#include <cstdint>

struct RemoteConfig {
    std::atomic<bool> pending{false};
    float z_limit = 0;
    int persist_n = 0;
    float ema_alpha = 0;
    int cycle_s = 0;
    int release_n = -1;   // -1 = não veio na mensagem
    bool reset_baseline = false;
};

namespace net {
void start(RemoteConfig* rc);             // não bloqueia; reconecta sozinho
bool mqtt_connected();
int publish(const char* sub, const void* data, size_t len, int qos, bool retain);  // ia376/<m>/<sub>
int rssi();
const char* machine_id();
}
