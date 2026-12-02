# Compatível com ESP-IDF 5.1+ e 6.x
set(reqs esp_timer esp_wifi esp_netif esp_event nvs_flash)
if(IDF_VERSION_MAJOR GREATER_EQUAL 6 OR (IDF_VERSION_MAJOR EQUAL 5 AND IDF_VERSION_MINOR GREATER_EQUAL 3))
    list(APPEND reqs esp_driver_uart esp_driver_usb_serial_jtag)   # drivers separados (5.3+)
else()
    list(APPEND reqs driver)
endif()
if(IDF_VERSION_MAJOR LESS 6)
    list(APPEND reqs mqtt json)   # no 6.x vêm do Component Manager (idf_component.yml)
endif()

idf_component_register(
    SRCS "main.cpp" "sensor_link.cpp" "net.cpp" "ml_model.cpp"
         "core/rfft.cpp" "core/features.cpp" "core/detector.cpp"
    INCLUDE_DIRS "." "core"
    REQUIRES ${reqs})
target_compile_options(${COMPONENT_LIB} PRIVATE -O2 -Wno-missing-field-initializers -Wno-error)
