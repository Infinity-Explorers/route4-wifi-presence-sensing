#include <WiFi.h>

const char* targetSSID = "LabRouter";
const char* targetBSSID = "AA:BB:CC:DD:EE:FF";

void setup() {
    Serial.begin(115200);
    WiFi.mode(WIFI_STA);

    Serial.println("ESP32 Started");
}

void loop() {
    int numberOfNetworks = WiFi.scanNetworks();

    if (numberOfNetworks < 0) {
        Serial.println("WiFi Scan Failed");
        WiFi.scanDelete();
        delay(5000);
        return;
    }

    bool routerFound = false;

    for (int i = 0; i < numberOfNetworks; i++) {
        String currentSSID = WiFi.SSID(i);
        String currentBSSID = WiFi.BSSIDstr(i);

        if (currentSSID == targetSSID &&
            currentBSSID.equalsIgnoreCase(targetBSSID)) {

            routerFound = true;

            unsigned long esp32Millis = millis();

            int channel = WiFi.channel(i);
            int rssi = WiFi.RSSI(i);

            Serial.printf(
                "DATA,%lu,\"%s\",\"%s\",%d,%d\n",
                esp32Millis,
                currentSSID.c_str(),
                currentBSSID.c_str(),
                channel,
                rssi
            );

            break;
        }
    }

    if (!routerFound) {
        Serial.println("Target Router Not Found");
    }

    WiFi.scanDelete();

    delay(5000);
}