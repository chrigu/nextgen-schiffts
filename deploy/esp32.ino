// ESP32 + Waveshare 4.2" e-paper (400x300, black/white): rain now and a 3-day forecast
// from the schiffts API.
//
// Libraries (Library Manager): ArduinoJson v7, GxEPD2 (brings Adafruit GFX).
// Put weather_icons.h (same folder; generate it with `python -m schiffts.icons`) next to this file.
// Fill in the constants below.
//
// Not tested on hardware. Check two things on your panel:
//  - the driver class (DISPLAY_CLASS). GxEPD2_420 is the older 4.2" panel; the newer "V2" panel
//    is usually GxEPD2_420_GDEY042T81. A tri-colour (red) panel needs GxEPD2_3C<GxEPD2_420c, ...>.
//  - the pins. These are those of Waveshare's e-Paper ESP32 Driver Board.
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <ArduinoJson.h>
#include <GxEPD2_BW.h>
#include <Fonts/FreeSansBold24pt7b.h>
#include <Fonts/FreeSansBold12pt7b.h>
#include <Fonts/FreeSans9pt7b.h>
#include <time.h>
#include "weather_icons.h"

const char *WIFI_SSID = "your-wifi";
const char *WIFI_PASS = "your-password";
const char *BASE = "https://rain.example.ch";
const char *QUERY = "lat=47.3769&lon=8.5417&token=YOUR_TOKEN";

const uint32_t RAIN_EVERY_MS = 5UL * 60 * 1000;      // radar: a new picture every 5 minutes
const uint32_t WEATHER_EVERY_MS = 30UL * 60 * 1000;  // the forecast changes slowly
const uint32_t FULL_REFRESH_MS = 60UL * 60 * 1000;   // a full (flashing) refresh clears ghosting

#define DISPLAY_CLASS GxEPD2_BW<GxEPD2_420, GxEPD2_420::HEIGHT>
const int PIN_CS = 15, PIN_DC = 27, PIN_RST = 26, PIN_BUSY = 25;
const int PIN_SCK = 13, PIN_MISO = 12, PIN_MOSI = 14;
DISPLAY_CLASS display(GxEPD2_420(PIN_CS, PIN_DC, PIN_RST, PIN_BUSY));

// All members are int, so the structs have no padding and memcmp can compare them.
struct Rain {
  int ok = 0;
  int wet, lvl, out, in, peak, ty, stale;
};
struct Weather {
  int ok = 0;
  int ic, t, stale;
  int di[3], hi[3], lo[3];
};
Rain rain, shownRain;
Weather wx, shownWx;
bool shownOnce = false;
uint32_t lastRain = 0, lastWeather = 0, lastFull = 0;
bool haveRain = false, haveWeather = false;

// GET a schiffts endpoint and parse the JSON. Returns false on any failure.
bool fetchJson(const char *path, JsonDocument &doc) {
  WiFiClientSecure client;
  client.setInsecure();  // no certificate check; for a pinned check use client.setCACert(...)
  HTTPClient http;
  String url = String(BASE) + path + "?" + QUERY;
  if (!http.begin(client, url)) return false;
  http.setTimeout(15000);
  bool ok = false;
  int code = http.GET();
  if (code == 200) ok = !deserializeJson(doc, http.getString());
  else Serial.printf("%s: HTTP %d\n", path, code);
  http.end();
  return ok;
}

void updateRain() {
  JsonDocument doc;
  if (!fetchJson("/v1/esp", doc)) return;
  // wet 0/1 | lvl 0-9 now | out minutes until it stops | in minutes until the next rain
  // peak 0-9 | ty 0 none, 1 sleet, 2 snow, 3 freezing rain | stale 0/1  (-1 = none)
  rain = {1, doc["wet"] | 0, doc["lvl"] | 0, doc["out"] | -1, doc["in"] | -1,
          doc["peak"] | 0, doc["ty"] | 0, doc["stale"] | 0};
}

int iconId(int id) { return (id >= 0 && id < WEATHER_ICON_COUNT) ? id : WEATHER_ICON_OVERCAST; }

void updateWeather() {
  JsonDocument doc;
  if (!fetchJson("/v1/weather.esp", doc)) return;
  // ic icon now | t degrees now | di, hi, lo: icon, high and low of today and the next two days
  Weather w;
  w.ic = iconId(doc["ic"] | -1);
  w.t = doc["t"] | 0;
  w.stale = doc["stale"] | 0;
  for (int i = 0; i < 3; i++) {
    w.di[i] = iconId(doc["di"][i] | -1);
    w.hi[i] = doc["hi"][i] | 0;
    w.lo[i] = doc["lo"][i] | 0;
  }
  w.ok = 1;
  wx = w;
}

// ---- drawing ------------------------------------------------------------------
void text(const GFXfont *font, int x, int y, const String &s) {
  display.setFont(font);
  display.setCursor(x, y);
  display.print(s);
}

int textWidth(const GFXfont *font, const String &s) {
  int16_t x1, y1;
  uint16_t w, h;
  display.setFont(font);
  display.getTextBounds(s, 0, 0, &x1, &y1, &w, &h);
  return w;
}

// "7°": the fonts have no degree sign, so draw the ring ourselves.
void drawTemp(const GFXfont *font, int x, int baseline, int deg, int ring) {
  String s = String(deg);
  text(font, x, baseline, s);
  int cx = x + textWidth(font, s) + ring + 4;
  display.drawCircle(cx, baseline - (font == &FreeSansBold24pt7b ? 30 : 12), ring, GxEPD_BLACK);
  display.drawCircle(cx, baseline - (font == &FreeSansBold24pt7b ? 30 : 12), ring - 1, GxEPD_BLACK);
}

String precip(int ty) {
  switch (ty) {
    case 1: return "Sleet";
    case 2: return "Snow";
    case 3: return "Freezing rain";
    default: return "Rain";
  }
}

String dayLabel(int i) {
  if (i == 0) return "Today";
  if (i == 1) return "Tomorrow";
  struct tm t;
  if (!getLocalTime(&t, 100)) return "+2 days";
  time_t later = mktime(&t) + 2 * 24 * 3600;
  localtime_r(&later, &t);
  char buf[12];
  strftime(buf, sizeof buf, "%A", &t);
  return buf;
}

void drawScreen() {
  display.fillScreen(GxEPD_WHITE);
  display.setTextColor(GxEPD_BLACK);

  // top left: the weather now
  if (wx.ok) {
    display.drawBitmap(10, 10, weather_icons_96[wx.ic], WEATHER_ICON_96, WEATHER_ICON_96, GxEPD_BLACK);
    drawTemp(&FreeSansBold24pt7b, 118, 78, wx.t, 6);
  } else {
    text(&FreeSans9pt7b, 10, 50, "no weather data");
  }

  // top right: the rain
  const int rx = 232;
  if (!rain.ok) {
    text(&FreeSans9pt7b, rx, 50, "no rain data");
  } else if (rain.wet) {
    text(&FreeSansBold12pt7b, rx, 40, precip(rain.ty) + " now");
    text(&FreeSans9pt7b, rx, 66, rain.out >= 0 ? "stops in " + String(rain.out) + " min" : "no end in sight");
    text(&FreeSans9pt7b, rx, 88, "intensity " + String(rain.lvl) + "/9");
  } else {
    text(&FreeSansBold12pt7b, rx, 40, "Dry");
    text(&FreeSans9pt7b, rx, 66, rain.in >= 0 ? precip(rain.ty) + " in " + String(rain.in) + " min" : "no rain in sight");
  }
  if (rain.ok && rain.stale) text(&FreeSans9pt7b, rx, 112, "(radar data old)");

  display.drawFastHLine(10, 135, 380, GxEPD_BLACK);

  // bottom: today and the next two days
  if (wx.ok) {
    for (int i = 0; i < 3; i++) {
      int colx = 10 + i * 127;  // columns 127 px wide
      String label = dayLabel(i);
      text(&FreeSans9pt7b, colx + (127 - textWidth(&FreeSans9pt7b, label)) / 2, 165, label);
      display.drawBitmap(colx + (127 - WEATHER_ICON_48) / 2, 178, weather_icons_48[wx.di[i]],
                         WEATHER_ICON_48, WEATHER_ICON_48, GxEPD_BLACK);
      String range = String(wx.hi[i]) + " / " + String(wx.lo[i]);
      text(&FreeSansBold12pt7b, colx + (127 - textWidth(&FreeSansBold12pt7b, range)) / 2, 262, range);
    }
    if (wx.stale) text(&FreeSans9pt7b, 10, 292, "(forecast old)");
  }
}

bool changed() {
  return !shownOnce || memcmp(&rain, &shownRain, sizeof rain) != 0 || memcmp(&wx, &shownWx, sizeof wx) != 0;
}

void refreshDisplay() {
  if (!changed()) return;
  uint32_t now = millis();
  bool full = !shownOnce || now - lastFull > FULL_REFRESH_MS;
  if (full) {
    display.setFullWindow();
    lastFull = now;
  } else {
    display.setPartialWindow(0, 0, display.width(), display.height());
  }
  display.firstPage();
  do {
    drawScreen();
  } while (display.nextPage());
  shownRain = rain;
  shownWx = wx;
  shownOnce = true;
}

void connectWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) delay(500);
}

void setup() {
  Serial.begin(115200);
  SPI.begin(PIN_SCK, PIN_MISO, PIN_MOSI, PIN_CS);
  display.init(115200);
  display.setRotation(0);  // 400 wide, 300 high
  connectWifi();
  configTzTime("CET-1CEST,M3.5.0,M10.5.0/3", "pool.ntp.org");  // Swiss time, for the weekday
}

void loop() {
  uint32_t now = millis();
  connectWifi();
  if (WiFi.status() == WL_CONNECTED) {
    if (!haveRain || now - lastRain >= RAIN_EVERY_MS) {
      updateRain();
      lastRain = now;
      haveRain = true;
    }
    if (!haveWeather || now - lastWeather >= WEATHER_EVERY_MS) {
      updateWeather();
      lastWeather = now;
      haveWeather = true;
    }
  }
  refreshDisplay();
  delay(30 * 1000);
}
