#include <Arduino.h>
#include <BleHid.h>
#include <HidCommands.h>
#include <StatusLed.h>   // pin and polarity come from build flags in platformio.ini

void onConnected() {
    StatusLed::set(true);
    Serial.println(">> Client CONNECTED");
}

void onDisconnected() {
    StatusLed::set(false);
    Serial.println(">> Client DISCONNECTED");
}

void setup() {
    StatusLed::begin();

    Serial.begin(115200);
    delay(2000);

    Serial.println("--- ESP32-C3 HID Starting ---");
    hidPrintHelp(Serial);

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
        if (line.length() > 0) hidRunCommand(line, Serial);
    }

    // Status LED: blink while not connected, solid while connected
    StatusLed::update(bleHid.isConnected());

    delay(10);
}
