#include "BleHid.h"

// Global instance
BleHid bleHid;

// HID Report Descriptor
const uint8_t BleHid::_hidReportDescriptor[] = {
    // Report ID 1: Keyboard
    0x05, 0x01, 0x09, 0x06, 0xA1, 0x01, 0x85, 0x01, 0x05, 0x07, 0x19, 0xE0, 0x29, 0xE7,
    0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x08, 0x81, 0x02, 0x95, 0x01, 0x75, 0x08,
    0x81, 0x03, 0x95, 0x06, 0x75, 0x08, 0x15, 0x00, 0x25, 0x65, 0x05, 0x07, 0x19, 0x00,
    0x29, 0x65, 0x81, 0x00, 0xC0,

    // Report ID 2: Mouse
    0x05, 0x01, 0x09, 0x02, 0xA1, 0x01, 0x85, 0x02, 0x09, 0x01, 0xA1, 0x00, 0x05, 0x09,
    0x19, 0x01, 0x29, 0x03, 0x15, 0x00, 0x25, 0x01, 0x95, 0x03, 0x75, 0x01, 0x81, 0x02,
    0x95, 0x01, 0x75, 0x05, 0x81, 0x03, 0x05, 0x01, 0x09, 0x30, 0x09, 0x31, 0x09, 0x38,
    0x15, 0x81, 0x25, 0x7F, 0x75, 0x08, 0x95, 0x03, 0x81, 0x06, 0xC0, 0xC0
};

const size_t BleHid::_hidReportDescriptorSize = sizeof(BleHid::_hidReportDescriptor);

// Pointer to the active instance for callbacks
static BleHid* _activeInstance = nullptr;

// Server callbacks
class BleHidServerCallbacks : public NimBLEServerCallbacks {
    void onConnect(NimBLEServer* pServer, NimBLEConnInfo& connInfo) override {
        if (_activeInstance) {
            _activeInstance->_connected = true;
            _activeInstance->_buttons = 0;   // no buttons held from a previous connection
            pServer->updateConnParams(connInfo.getConnHandle(), 6, 32, 0, 200);
            if (_activeInstance->_connectCallback) {
                _activeInstance->_connectCallback();
            }
        }
    }

    void onDisconnect(NimBLEServer* pServer, NimBLEConnInfo& connInfo, int reason) override {
        if (_activeInstance) {
            _activeInstance->_connected = false;
            if (_activeInstance->_disconnectCallback) {
                _activeInstance->_disconnectCallback();
            }
            pServer->getAdvertising()->start();
        }
    }
};

BleHid::BleHid()
    : _server(nullptr)
    , _hid(nullptr)
    , _inputKeyboard(nullptr)
    , _inputMouse(nullptr)
    , _connected(false)
    , _connectCallback(nullptr)
    , _disconnectCallback(nullptr) {
}

void BleHid::begin(const char* deviceName) {
    _activeInstance = this;
    _name = deviceName;

    NimBLEDevice::init(deviceName);
    NimBLEDevice::setSecurityAuth(true, false, false);
    NimBLEDevice::setSecurityIOCap(BLE_HS_IO_NO_INPUT_OUTPUT);

    _server = NimBLEDevice::createServer();
    _server->setCallbacks(new BleHidServerCallbacks());

    _hid = new NimBLEHIDDevice(_server);
    _hid->setReportMap(const_cast<uint8_t*>(_hidReportDescriptor), _hidReportDescriptorSize);
    _hid->setPnp(0x02, 0xE502, 0xA111, 0x0210);
    _hid->setHidInfo(0x00, 0x01);

    _inputKeyboard = _hid->getInputReport(1);
    _inputMouse = _hid->getInputReport(2);

    _hid->setBatteryLevel(100);
    _hid->startServices();

    NimBLEAdvertising* pAdvertising = NimBLEDevice::getAdvertising();
    pAdvertising->setAppearance(0x03C0);
    pAdvertising->addServiceUUID(_hid->getHidService()->getUUID());
    pAdvertising->enableScanResponse(true);
    // NimBLE 2.x doesn't advertise the device name unless asked; without it hosts show a cached
    // or blank name. With scan response enabled the name goes there (max 29 chars).
    pAdvertising->setName(deviceName);
    pAdvertising->start();
}

bool BleHid::isConnected() const {
    return _connected;
}

void BleHid::onConnect(BleHidConnectCallback callback) {
    _connectCallback = callback;
}

void BleHid::onDisconnect(BleHidDisconnectCallback callback) {
    _disconnectCallback = callback;
}

void BleHid::sendKey(uint8_t keyCode, uint8_t modifiers) {
    if (!_connected || !_inputKeyboard) return;

    uint8_t report[] = {modifiers, 0, keyCode, 0, 0, 0, 0, 0};
    _inputKeyboard->setValue(report, sizeof(report));
    _inputKeyboard->notify();

    delay(15);

    releaseAllKeys();
}

void BleHid::releaseAllKeys() {
    if (!_inputKeyboard) return;

    uint8_t release[] = {0, 0, 0, 0, 0, 0, 0, 0};
    _inputKeyboard->setValue(release, sizeof(release));
    _inputKeyboard->notify();
}

void BleHid::sendText(const char* text) {
    if (!_connected || !_inputKeyboard) return;

    for (int i = 0; text[i] != '\0'; i++) {
        uint16_t keyData = asciiToKeycode(text[i]);
        if (keyData == 0) continue;

        uint8_t keycode = keyData & 0xFF;
        uint8_t modifier = (keyData >> 8) & 0xFF;

        uint8_t report[] = {modifier, 0, keycode, 0, 0, 0, 0, 0};
        _inputKeyboard->setValue(report, sizeof(report));
        _inputKeyboard->notify();

        delay(20);

        uint8_t release[] = {0, 0, 0, 0, 0, 0, 0, 0};
        _inputKeyboard->setValue(release, sizeof(release));
        _inputKeyboard->notify();

        delay(10);
    }
}

void BleHid::moveMouse(int8_t x, int8_t y, int8_t wheel) {
    if (!_connected || !_inputMouse) return;

    // Keep held buttons in the report so moves while a button is down are drags.
    uint8_t report[] = {_buttons, static_cast<uint8_t>(x), static_cast<uint8_t>(y), static_cast<uint8_t>(wheel)};
    _inputMouse->setValue(report, sizeof(report));
    _inputMouse->notify();
}

void BleHid::clickButton(uint8_t button) {
    if (!_connected || !_inputMouse) return;

    uint8_t report[] = {static_cast<uint8_t>(_buttons | button), 0, 0, 0};
    _inputMouse->setValue(report, sizeof(report));
    _inputMouse->notify();

    delay(15);

    uint8_t after[] = {_buttons, 0, 0, 0};   // back to whatever was held before the click
    _inputMouse->setValue(after, sizeof(after));
    _inputMouse->notify();
}

void BleHid::pressButton(uint8_t button) {
    if (!_connected || !_inputMouse) return;

    _buttons |= button;
    uint8_t report[] = {_buttons, 0, 0, 0};
    _inputMouse->setValue(report, sizeof(report));
    _inputMouse->notify();
}

void BleHid::releaseButton() {
    if (!_inputMouse) return;

    _buttons = 0;
    uint8_t release[] = {0, 0, 0, 0};
    _inputMouse->setValue(release, sizeof(release));
    _inputMouse->notify();
}

uint16_t BleHid::asciiToKeycode(char c) {
    // a-z
    if (c >= 'a' && c <= 'z') {
        return (c - 'a' + 0x04);
    }
    // A-Z (needs shift)
    if (c >= 'A' && c <= 'Z') {
        return ((c - 'A' + 0x04) | (MOD_LSHIFT << 8));
    }
    // 1-9
    if (c >= '1' && c <= '9') {
        return (c - '1' + 0x1E);
    }
    // 0
    if (c == '0') return 0x27;

    // Special characters
    switch (c) {
        case '\n': case '\r': return 0x28;  // Enter
        case '\t': return 0x2B;              // Tab
        case ' ':  return 0x2C;              // Space
        case '-':  return 0x2D;
        case '=':  return 0x2E;
        case '[':  return 0x2F;
        case ']':  return 0x30;
        case '\\': return 0x31;
        case ';':  return 0x33;
        case '\'': return 0x34;
        case '`':  return 0x35;
        case ',':  return 0x36;
        case '.':  return 0x37;
        case '/':  return 0x38;

        // Shifted symbols
        case '!':  return 0x1E | (MOD_LSHIFT << 8);
        case '@':  return 0x1F | (MOD_LSHIFT << 8);
        case '#':  return 0x20 | (MOD_LSHIFT << 8);
        case '$':  return 0x21 | (MOD_LSHIFT << 8);
        case '%':  return 0x22 | (MOD_LSHIFT << 8);
        case '^':  return 0x23 | (MOD_LSHIFT << 8);
        case '&':  return 0x24 | (MOD_LSHIFT << 8);
        case '*':  return 0x25 | (MOD_LSHIFT << 8);
        case '(':  return 0x26 | (MOD_LSHIFT << 8);
        case ')':  return 0x27 | (MOD_LSHIFT << 8);
        case '_':  return 0x2D | (MOD_LSHIFT << 8);
        case '+':  return 0x2E | (MOD_LSHIFT << 8);
        case '{':  return 0x2F | (MOD_LSHIFT << 8);
        case '}':  return 0x30 | (MOD_LSHIFT << 8);
        case '|':  return 0x31 | (MOD_LSHIFT << 8);
        case ':':  return 0x33 | (MOD_LSHIFT << 8);
        case '"':  return 0x34 | (MOD_LSHIFT << 8);
        case '~':  return 0x35 | (MOD_LSHIFT << 8);
        case '<':  return 0x36 | (MOD_LSHIFT << 8);
        case '>':  return 0x37 | (MOD_LSHIFT << 8);
        case '?':  return 0x38 | (MOD_LSHIFT << 8);

        default: return 0;
    }
}

// Special key name to HID keycode mapping
struct SpecialKeyMapping {
    const char* name;
    uint8_t keycode;
};

static const SpecialKeyMapping specialKeys[] = {
    // Common names
    {"return", KEY_ENTER},
    {"enter", KEY_ENTER},
    {"esc", KEY_ESCAPE},
    {"escape", KEY_ESCAPE},
    {"backspace", KEY_BACKSPACE},
    {"bs", KEY_BACKSPACE},
    {"tab", KEY_TAB},
    {"space", KEY_SPACE},
    {"capslock", KEY_CAPSLOCK},
    {"caps", KEY_CAPSLOCK},

    // Function keys
    {"f1", KEY_F1}, {"f2", KEY_F2}, {"f3", KEY_F3}, {"f4", KEY_F4},
    {"f5", KEY_F5}, {"f6", KEY_F6}, {"f7", KEY_F7}, {"f8", KEY_F8},
    {"f9", KEY_F9}, {"f10", KEY_F10}, {"f11", KEY_F11}, {"f12", KEY_F12},

    // Navigation
    {"insert", KEY_INSERT}, {"ins", KEY_INSERT},
    {"delete", KEY_DELETE}, {"del", KEY_DELETE},
    {"home", KEY_HOME},
    {"end", KEY_END},
    {"pageup", KEY_PAGEUP}, {"pgup", KEY_PAGEUP},
    {"pagedown", KEY_PAGEDOWN}, {"pgdn", KEY_PAGEDOWN},

    // Arrow keys
    {"up", KEY_UP},
    {"down", KEY_DOWN},
    {"left", KEY_LEFT},
    {"right", KEY_RIGHT},

    // Other
    {"printscreen", KEY_PRINTSCREEN}, {"prtsc", KEY_PRINTSCREEN},
    {"scrolllock", KEY_SCROLLLOCK},
    {"pause", KEY_PAUSE},
    {"numlock", KEY_NUMLOCK},

    {nullptr, 0}  // Terminator
};

uint8_t BleHid::parseSpecialKey(const char* name) {
    // Convert to lowercase for comparison
    String lowerName = String(name);
    lowerName.toLowerCase();

    for (int i = 0; specialKeys[i].name != nullptr; i++) {
        if (lowerName.equals(specialKeys[i].name)) {
            return specialKeys[i].keycode;
        }
    }
    return 0;
}

uint8_t BleHid::parseModifiers(const char* input, const char** keyPart) {
    uint8_t modifiers = 0;
    String str = String(input);
    int lastPlus = -1;
    int pos = 0;

    // Find all modifier+key combinations
    while (true) {
        int plusPos = str.indexOf('+', pos);
        if (plusPos == -1) break;

        String mod = str.substring(pos, plusPos);
        mod.toLowerCase();

        if (mod.equals("ctrl") || mod.equals("control")) {
            modifiers |= MOD_LCTRL;
        } else if (mod.equals("shift")) {
            modifiers |= MOD_LSHIFT;
        } else if (mod.equals("alt")) {
            modifiers |= MOD_LALT;
        } else if (mod.equals("gui") || mod.equals("win") || mod.equals("cmd") || mod.equals("meta")) {
            modifiers |= MOD_LGUI;
        } else {
            // Not a modifier, stop parsing
            break;
        }

        lastPlus = plusPos;
        pos = plusPos + 1;
    }

    // Set keyPart to point after the last modifier
    if (lastPlus >= 0) {
        *keyPart = input + lastPlus + 1;
    } else {
        *keyPart = input;
    }

    return modifiers;
}

void BleHid::sendChar(const char* input) {
    if (!_connected || !_inputKeyboard) return;

    uint8_t keycode = 0;
    uint8_t modifiers = 0;

    // Parse modifiers first (e.g., "Ctrl+Shift+a")
    const char* keyPart = input;
    modifiers = parseModifiers(input, &keyPart);

    // Check if it's a special key in angle brackets (e.g., "<return>")
    if (keyPart[0] == '<') {
        // Find closing bracket
        const char* end = strchr(keyPart, '>');
        if (end) {
            int len = end - keyPart - 1;
            char keyName[32];
            if (len > 0 && len < 31) {
                strncpy(keyName, keyPart + 1, len);
                keyName[len] = '\0';
                keycode = parseSpecialKey(keyName);
            }
        }
    }
    // Single character
    else if (keyPart[0] != '\0' && keyPart[1] == '\0') {
        uint16_t keyData = asciiToKeycode(keyPart[0]);
        keycode = keyData & 0xFF;
        modifiers |= (keyData >> 8) & 0xFF;  // Add shift if needed for uppercase
    }
    // Try as special key name without brackets (e.g., "return")
    else {
        keycode = parseSpecialKey(keyPart);
    }

    if (keycode != 0) {
        sendKey(keycode, modifiers);
    }
}