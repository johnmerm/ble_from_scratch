#include <Arduino.h>
#include "BleHid.h"

// --- PIN DEFINITIONS ---
#define LED_PIN 8
#define LED_ON  LOW
#define LED_OFF HIGH
#define BUTTON_PIN 9

void onConnected() {
    digitalWrite(LED_PIN, LED_ON);
    Serial.println(">> Client CONNECTED");
}

void onDisconnected() {
    digitalWrite(LED_PIN, LED_OFF);
    Serial.println(">> Client DISCONNECTED");
}

void setup() {
    pinMode(LED_PIN, OUTPUT);
    pinMode(BUTTON_PIN, INPUT_PULLUP);
    digitalWrite(LED_PIN, LED_OFF);

    Serial.begin(115200);
    delay(2000);

    Serial.println("--- ESP32-C3 HID Starting ---");
    Serial.println("Commands:");
    Serial.println("  c <char>      : Send char (e.g., c A, c <return>, c Ctrl+a)");
    Serial.println("  t <text>      : Type text string (e.g., t Hello World!)");
    Serial.println("  m <x> <y>     : Move mouse (e.g., m 10 -10)");
    Serial.println("  b <btn>       : Click button (1=Left, 2=Right)");
    Serial.println("  k <key> [mod] : Raw key code (e.g., k 4 for 'a')");
    Serial.println("Special keys: <return>, <space>, <tab>, <backspace>, <esc>");
    Serial.println("              <home>, <end>, <up>, <down>, <left>, <right>");
    Serial.println("              <f1>-<f12>, <delete>, <insert>, <pageup>, <pagedown>");
    Serial.println("Modifiers: Ctrl+, Shift+, Alt+, Gui+ (combinable)");

    bleHid.onConnect(onConnected);
    bleHid.onDisconnect(onDisconnected);
    bleHid.begin("C3-SuperMini-HID");

    Serial.println("BLE HID started. Waiting for connection...");
}

void loop() {
    // Handle serial commands
    if (Serial.available() > 0) {
        String line = Serial.readStringUntil('\n');
        line.trim();
        if (line.length() == 0) return;

        char cmd = line.charAt(0);

        if (cmd == 'm') {
            // format: m <x> <y>
            int sp1 = line.indexOf(' ');
            int sp2 = line.indexOf(' ', sp1 + 1);
            if (sp1 > 0) {
                String sX = (sp2 > 0) ? line.substring(sp1 + 1, sp2) : line.substring(sp1 + 1);
                String sY = (sp2 > 0) ? line.substring(sp2 + 1) : "0";
                bleHid.moveMouse(static_cast<int8_t>(sX.toInt()), static_cast<int8_t>(sY.toInt()));
                Serial.printf("Mouse move: %d, %d\n", sX.toInt(), sY.toInt());
            }
        }
        else if (cmd == 'k') {
            // format: k <key> [modifier]
            int sp1 = line.indexOf(' ');
            int sp2 = line.indexOf(' ', sp1 + 1);
            if (sp1 > 0) {
                String sKey = (sp2 > 0) ? line.substring(sp1 + 1, sp2) : line.substring(sp1 + 1);
                uint8_t modifier = (sp2 > 0) ? static_cast<uint8_t>(line.substring(sp2 + 1).toInt()) : 0;
                bleHid.sendKey(static_cast<uint8_t>(sKey.toInt()), modifier);
                Serial.printf("Key: %d, Mod: 0x%02X\n", sKey.toInt(), modifier);
            }
        }
        else if (cmd == 'c') {
            // format: c <char> (e.g., c A, c <return>, c Ctrl+a)
            int sp1 = line.indexOf(' ');
            if (sp1 > 0) {
                String charStr = line.substring(sp1 + 1);
                bleHid.sendChar(charStr.c_str());
                Serial.printf("Char: %s\n", charStr.c_str());
            }
        }
        else if (cmd == 't') {
            // format: t <text>
            int sp1 = line.indexOf(' ');
            if (sp1 > 0) {
                String text = line.substring(sp1 + 1);
                bleHid.sendText(text.c_str());
                Serial.printf("Text: %s\n", text.c_str());
            }
        }
        else if (cmd == 'b') {
            // format: b <btn>
            int sp1 = line.indexOf(' ');
            if (sp1 > 0) {
                uint8_t btn = static_cast<uint8_t>(line.substring(sp1 + 1).toInt());
                bleHid.clickButton(btn);
                Serial.printf("Button: %d\n", btn);
            }
        }
    }

    // Status LED blink when not connected
    if (!bleHid.isConnected()) {
        static unsigned long lastBlink = 0;
        if (millis() - lastBlink > 500) {
            lastBlink = millis();
            digitalWrite(LED_PIN, !digitalRead(LED_PIN));
        }
    }

    delay(10);
}