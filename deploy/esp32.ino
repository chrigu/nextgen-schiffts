// ESP32: ask the schiffts API whether it rains, once every 5 minutes.
// Needs the ArduinoJson library (v7). Fill in the four constants.
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <ArduinoJson.h>

const char *WIFI_SSID = "your-wifi";
const char *WIFI_PASS = "your-password";
const char *URL = "https://rain.example.ch/v1/esp?lat=47.3769&lon=8.5417&token=YOUR_TOKEN";

void setup() {
  Serial.begin(115200);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  while (WiFi.status() != WL_CONNECTED) delay(500);
}

void loop() {
  WiFiClientSecure client;
  client.setInsecure();  // no certificate check; for a pinned check use client.setCACert(...)
  HTTPClient http;
  if (http.begin(client, URL)) {
    int code = http.GET();
    if (code == 200) {
      JsonDocument doc;
      if (!deserializeJson(doc, http.getString())) {
        // wet 0/1 | lvl 0-9 now | out minutes until it stops | in minutes until the next rain
        // peak 0-9 | ty 0 none, 1 sleet, 2 snow, 3 freezing rain | stale 0/1  (-1 = none)
        Serial.printf("wet=%d lvl=%d out=%d in=%d peak=%d ty=%d stale=%d\n",
                      (int)doc["wet"], (int)doc["lvl"], (int)doc["out"], (int)doc["in"],
                      (int)doc["peak"], (int)doc["ty"], (int)doc["stale"]);
      }
    } else {
      Serial.printf("HTTP %d\n", code);
    }
    http.end();
  }
  delay(5 * 60 * 1000);
}
