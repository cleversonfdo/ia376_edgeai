#include "net.hpp"

#include <cstdio>
#include <cstring>

#include "cJSON.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "mqtt_client.h"
#include "sdkconfig.h"

static const char* TAG = "net";
static esp_mqtt_client_handle_t s_mqtt = nullptr;
static std::atomic<bool> s_connected{false};
static RemoteConfig* s_rc = nullptr;
static char s_topic_cfg[48];

namespace net {

const char* machine_id() { return CONFIG_EDGE_MACHINE_ID; }
bool mqtt_connected() { return s_connected.load(); }

int rssi() {
    wifi_ap_record_t ap;
    return esp_wifi_sta_get_ap_info(&ap) == ESP_OK ? ap.rssi : 0;
}

int publish(const char* sub, const void* data, size_t len, int qos, bool retain) {
    if (!s_mqtt || !s_connected) return -1;
    char topic[64];
    std::snprintf(topic, sizeof topic, "ia376/%s/%s", CONFIG_EDGE_MACHINE_ID, sub);
    return esp_mqtt_client_publish(s_mqtt, topic, (const char*)data, (int)len, qos, retain);
}

static void on_config(const char* data, int len) {
    cJSON* j = cJSON_ParseWithLength(data, len);
    if (!j) return;
    auto num = [&](const char* k, double def) {
        cJSON* it = cJSON_GetObjectItem(j, k);
        return cJSON_IsNumber(it) ? it->valuedouble : def;
    };
    s_rc->z_limit = (float)num("z_limit", 0);
    s_rc->persist_n = (int)num("persist_n", 0);
    s_rc->ema_alpha = (float)num("ema_alpha", 0);
    s_rc->cycle_s = (int)num("cycle_s", 0);
    s_rc->release_n = (int)num("release_n", -1);
    s_rc->reset_baseline = cJSON_IsTrue(cJSON_GetObjectItem(j, "reset_baseline"));
    s_rc->pending = true;     // aplicado pelo laço principal, entre ciclos
    cJSON_Delete(j);
    ESP_LOGW(TAG, "config recebida");
}

static void mqtt_handler(void*, esp_event_base_t, int32_t id, void* data) {
    auto* ev = static_cast<esp_mqtt_event_handle_t>(data);
    switch ((esp_mqtt_event_id_t)id) {
    case MQTT_EVENT_CONNECTED: {
        s_connected = true;
        esp_mqtt_client_subscribe(s_mqtt, s_topic_cfg, 1);
        char st[96];
        int n = std::snprintf(st, sizeof st, "{\"online\":true,\"fw\":\"edge_node\",\"target\":\"%s\"}",
                              CONFIG_IDF_TARGET);
        publish("status", st, n, 1, true);
        ESP_LOGW(TAG, "MQTT conectado");
        break;
    }
    case MQTT_EVENT_DISCONNECTED: s_connected = false; break;
    case MQTT_EVENT_DATA:
        if (ev->topic_len == (int)std::strlen(s_topic_cfg) &&
            std::strncmp(ev->topic, s_topic_cfg, ev->topic_len) == 0)
            on_config(ev->data, ev->data_len);
        break;
    default: break;
    }
}

static void wifi_handler(void*, esp_event_base_t base, int32_t id, void*) {
    if (base == WIFI_EVENT && (id == WIFI_EVENT_STA_START || id == WIFI_EVENT_STA_DISCONNECTED)) {
        s_connected = false;
        esp_wifi_connect();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ESP_LOGW(TAG, "IP obtido");   // o cliente MQTT (já iniciado) reconecta sozinho
    }
}

void start(RemoteConfig* rc) {
    s_rc = rc;
    std::snprintf(s_topic_cfg, sizeof s_topic_cfg, "ia376/%s/config", CONFIG_EDGE_MACHINE_ID);

    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t wc = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&wc));
    ESP_ERROR_CHECK(esp_event_handler_instance_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_handler, nullptr, nullptr));
    ESP_ERROR_CHECK(esp_event_handler_instance_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_handler, nullptr, nullptr));
    wifi_config_t sta = {};
    std::strncpy((char*)sta.sta.ssid, CONFIG_EDGE_WIFI_SSID, sizeof sta.sta.ssid);
    std::strncpy((char*)sta.sta.password, CONFIG_EDGE_WIFI_PASS, sizeof sta.sta.password);
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &sta));
    // economia de energia do rádio entre ciclos (modem sleep, padrão do IDF)
    esp_wifi_set_ps(WIFI_PS_MIN_MODEM);

    static char lwt_topic[48];
    std::snprintf(lwt_topic, sizeof lwt_topic, "ia376/%s/status", CONFIG_EDGE_MACHINE_ID);
    static char client_id[32];
    std::snprintf(client_id, sizeof client_id, "edge-%s", CONFIG_EDGE_MACHINE_ID);
    esp_mqtt_client_config_t mc = {};
    mc.broker.address.uri = CONFIG_EDGE_MQTT_URI;
    mc.credentials.client_id = client_id;
    mc.session.last_will.topic = lwt_topic;
    mc.session.last_will.msg = "{\"online\":false}";
    mc.session.last_will.qos = 1;
    mc.session.last_will.retain = 1;
    mc.session.keepalive = 15;
    s_mqtt = esp_mqtt_client_init(&mc);
    esp_mqtt_client_register_event(s_mqtt, MQTT_EVENT_ANY, mqtt_handler, nullptr);
    // o cliente MQTT reconecta sozinho; inicia uma vez e deixa rodar
    ESP_ERROR_CHECK(esp_wifi_start());
    esp_mqtt_client_start(s_mqtt);
}

}  // namespace net
