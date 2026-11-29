#include <WiFi.h>

// Set targetSSID to your 2.4 GHz router name (e.g. TE Data Wi-Fi SSID).
const char* targetSSID = "LabRouter";

// Optional: leave "" to match by SSID only, or set "AA:BB:CC:DD:EE:FF" to lock to one BSSID.
const char* targetBSSID = "";

// Optional: 0 = auto-discover and lock onto router channel; 1..14 = fixed channel.
const uint8_t targetChannel = 0;

const unsigned long SCAN_DELAY_MS = 250;
const uint32_t MAX_MS_PER_CHAN = 120;

uint8_t activeChannel = targetChannel;

void setup() {
    Serial.begin(115200);
    delay(100);

    WiFi.mode(WIFI_STA);
    WiFi.disconnect(true);
    delay(100);

    Serial.println("ESP32 Started");
}

void loop() {
    int numberOfNetworks = WiFi.scanNetworks(false, false, false, MAX_MS_PER_CHAN, activeChannel);

    if (numberOfNetworks < 0) {
        Serial.println("WiFi Scan Failed");
        WiFi.scanDelete();
        if (targetChannel == 0) {
            activeChannel = 0;
        }
        delay(1000);
        return;
    }

    int bestIndex = -1;
    int bestRSSI = -1000;
    bool filterByBSSID = (strlen(targetBSSID) > 0);

    for (int i = 0; i < numberOfNetworks; i++) {
        String currentSSID = WiFi.SSID(i);
        String currentBSSID = WiFi.BSSIDstr(i);

        bool ssidMatches = (currentSSID == targetSSID);
        bool bssidMatches = (!filterByBSSID || currentBSSID.equalsIgnoreCase(targetBSSID));

        if (ssidMatches && bssidMatches) {
            int rssi = WiFi.RSSI(i);
            if (rssi > bestRSSI) {
                bestRSSI = rssi;
                bestIndex = i;
            }
        }
    }

    if (bestIndex >= 0) {
        unsigned long esp32Millis = millis();
        String matchedSSID = WiFi.SSID(bestIndex);
        String matchedBSSID = WiFi.BSSIDstr(bestIndex);
        int channel = WiFi.channel(bestIndex);
        int rssi = WiFi.RSSI(bestIndex);

        if (targetChannel == 0 && channel >= 1 && channel <= 14) {
            activeChannel = (uint8_t)channel;
        }

        Serial.printf(
            "DATA,%lu,\"%s\",\"%s\",%d,%d\n",
            esp32Millis,
            matchedSSID.c_str(),
            matchedBSSID.c_str(),
            channel,
            rssi
        );

        WiFi.scanDelete();
        delay(SCAN_DELAY_MS);
    } else {
        WiFi.scanDelete();
        if (targetChannel == 0 && activeChannel != 0) {
            // Router may have changed channel; fall back to full scan immediately.
            activeChannel = 0;
        } else {
            Serial.println("Target Router Not Found");
            delay(1000);
        }
    }
}
