#pragma once
// BLE status LED: blinks (500 ms) while waiting for a host, solid on while connected.
// Configure per board with build flags:
//   -DSTATUS_LED_PIN=<gpio>        (-1 or unset = no LED)
//   -DSTATUS_LED_ACTIVE_LOW=1      (LED lit when the pin is LOW, e.g. C3 SuperMini GPIO8)

#include <Arduino.h>

#ifndef STATUS_LED_PIN
#define STATUS_LED_PIN -1
#endif
#ifndef STATUS_LED_ACTIVE_LOW
#define STATUS_LED_ACTIVE_LOW 0
#endif

namespace StatusLed {

inline void set(bool on) {
    if (STATUS_LED_PIN < 0) return;
    digitalWrite(STATUS_LED_PIN, (on != (bool)STATUS_LED_ACTIVE_LOW) ? HIGH : LOW);
}

inline void begin() {
    if (STATUS_LED_PIN < 0) return;
    pinMode(STATUS_LED_PIN, OUTPUT);
    set(false);
}

// Call every loop() with the current connection state.
inline void update(bool connected) {
    static bool lit = false;
    static uint32_t lastBlink = 0;
    if (connected) {
        if (!lit) { lit = true; set(true); }
        return;
    }
    if (millis() - lastBlink > 500) {
        lastBlink = millis();
        lit = !lit;
        set(lit);
    }
}

}  // namespace StatusLed
