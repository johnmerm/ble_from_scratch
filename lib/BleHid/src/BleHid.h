#ifndef BLE_HID_H
#define BLE_HID_H

#include <Arduino.h>
#include <NimBLEDevice.h>
#include <NimBLEHIDDevice.h>
#include <NimBLECharacteristic.h>

// Modifier key definitions
#define MOD_LCTRL  0x01
#define MOD_LSHIFT 0x02
#define MOD_LALT   0x04
#define MOD_LGUI   0x08
#define MOD_RCTRL  0x10
#define MOD_RSHIFT 0x20
#define MOD_RALT   0x40
#define MOD_RGUI   0x80

// Mouse button definitions
#define MOUSE_LEFT   1
#define MOUSE_RIGHT  2
#define MOUSE_MIDDLE 4

// Special key codes (HID usage codes)
#define KEY_ENTER      0x28
#define KEY_ESCAPE     0x29
#define KEY_BACKSPACE  0x2A
#define KEY_TAB        0x2B
#define KEY_SPACE      0x2C
#define KEY_CAPSLOCK   0x39
#define KEY_F1         0x3A
#define KEY_F2         0x3B
#define KEY_F3         0x3C
#define KEY_F4         0x3D
#define KEY_F5         0x3E
#define KEY_F6         0x3F
#define KEY_F7         0x40
#define KEY_F8         0x41
#define KEY_F9         0x42
#define KEY_F10        0x43
#define KEY_F11        0x44
#define KEY_F12        0x45
#define KEY_PRINTSCREEN 0x46
#define KEY_SCROLLLOCK 0x47
#define KEY_PAUSE      0x48
#define KEY_INSERT     0x49
#define KEY_HOME       0x4A
#define KEY_PAGEUP     0x4B
#define KEY_DELETE     0x4C
#define KEY_END        0x4D
#define KEY_PAGEDOWN   0x4E
#define KEY_RIGHT      0x4F
#define KEY_LEFT       0x50
#define KEY_DOWN       0x51
#define KEY_UP         0x52
#define KEY_NUMLOCK    0x53

// Callback types
typedef void (*BleHidConnectCallback)(void);
typedef void (*BleHidDisconnectCallback)(void);

class BleHid {
public:
    BleHid();

    // Initialize BLE HID with device name
    void begin(const char* deviceName = "ESP32-BLE-HID");

    // Connection status
    bool isConnected() const;

    // Name passed to begin() (what hosts see when pairing)
    const char* name() const { return _name.c_str(); }

    // Set callbacks for connection events
    void onConnect(BleHidConnectCallback callback);
    void onDisconnect(BleHidDisconnectCallback callback);

    // Keyboard functions
    void sendKey(uint8_t keyCode, uint8_t modifiers = 0);
    void sendChar(const char* input);  // User-friendly: "a", "A", "<return>", "Ctrl+a"
    void sendText(const char* text);
    void releaseAllKeys();

    // Utility
    static uint8_t parseSpecialKey(const char* name);
    static uint8_t parseModifiers(const char* input, const char** keyPart);

    // Mouse functions
    void moveMouse(int8_t x, int8_t y, int8_t wheel = 0);
    void clickButton(uint8_t button);
    void pressButton(uint8_t button);   // hold (for drags) until releaseButton()
    void releaseButton();               // releases all held buttons

    // Utility
    static uint16_t asciiToKeycode(char c);

private:
    NimBLEServer* _server;
    NimBLEHIDDevice* _hid;
    NimBLECharacteristic* _inputKeyboard;
    NimBLECharacteristic* _inputMouse;

    volatile bool _connected;
    uint8_t _buttons = 0;   // mouse buttons currently held (pressButton/releaseButton)
    std::string _name;

    BleHidConnectCallback _connectCallback;
    BleHidDisconnectCallback _disconnectCallback;

    static const uint8_t _hidReportDescriptor[];
    static const size_t _hidReportDescriptorSize;

    // Allow ServerCallbacks to access private members
    friend class BleHidServerCallbacks;
};

// Global instance for easy access
extern BleHid bleHid;

#endif // BLE_HID_H