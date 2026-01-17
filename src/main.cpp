#include <Arduino.h>
#include <NimBLEDevice.h>
#include <NimBLEHIDDevice.h>
#include <NimBLECharacteristic.h>

// --- PIN DEFINITIONS ---
// ESP32-C3 Super Mini LED is typically GPIO 8 and Active LOW
#define LED_PIN 8
#define LED_ON  LOW
#define LED_OFF HIGH

#define BUTTON_PIN 9

static NimBLEServer* bleServer = nullptr;
static NimBLEHIDDevice* hid = nullptr;
static NimBLECharacteristic* inputKeyboard = nullptr;
static NimBLECharacteristic* inputMouse = nullptr;

volatile bool isConnected = false;

// --- HID REPORT DESCRIPTOR ---
const uint8_t hidReportDescriptor[] = {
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

// --- CALLBACKS ---
class ServerCallbacks : public NimBLEServerCallbacks {
  void onConnect(NimBLEServer* pServer, NimBLEConnInfo& connInfo) override {
    isConnected = true;
    digitalWrite(LED_PIN, LED_ON);
    Serial.println(">> Client CONNECTED");

    // Update connection parameters for lower latency
    pServer->updateConnParams(connInfo.getConnHandle(), 6, 32, 0, 200);
  }

  void onDisconnect(NimBLEServer* pServer, NimBLEConnInfo& connInfo, int reason) override {
    isConnected = false;
    digitalWrite(LED_PIN, LED_OFF);
    Serial.println(">> Client DISCONNECTED");
    
    // Restart advertising to allow re-connection
    pServer->getAdvertising()->start();
  }
};

// --- MODIFIER KEY DEFINITIONS ---
#define MOD_LCTRL  0x01
#define MOD_LSHIFT 0x02
#define MOD_LALT   0x04
#define MOD_LGUI   0x08
#define MOD_RCTRL  0x10
#define MOD_RSHIFT 0x20
#define MOD_RALT   0x40
#define MOD_RGUI   0x80

// --- ASCII TO HID KEYCODE MAPPING ---
// Returns: keycode in lower byte, modifier (shift) in upper byte
uint16_t asciiToKeycode(char c) {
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

        default: return 0;  // Unknown character
    }
}

// --- INPUT HELPERS ---
void sendKey(uint8_t key, uint8_t modifiers = 0) {
    if (!isConnected || inputKeyboard == nullptr) {
        Serial.println("Err: Not connected or Keyboard not ready.");
        return;
    }

    Serial.printf("Sending Key: %d, Modifiers: 0x%02X\n", key, modifiers);
    uint8_t report[] = {modifiers, 0, key, 0, 0, 0, 0, 0};
    inputKeyboard->setValue(report, sizeof(report));
    inputKeyboard->notify();

    delay(15);

    uint8_t release[] = {0, 0, 0, 0, 0, 0, 0, 0};
    inputKeyboard->setValue(release, sizeof(release));
    inputKeyboard->notify();
}

void sendText(const char* text) {
    if (!isConnected || inputKeyboard == nullptr) {
        Serial.println("Err: Not connected or Keyboard not ready.");
        return;
    }

    Serial.printf("Sending Text: %s\n", text);

    for (int i = 0; text[i] != '\0'; i++) {
        uint16_t keyData = asciiToKeycode(text[i]);
        if (keyData == 0) {
            Serial.printf("Warning: Unknown char '%c' (0x%02X)\n", text[i], text[i]);
            continue;
        }

        uint8_t keycode = keyData & 0xFF;
        uint8_t modifier = (keyData >> 8) & 0xFF;

        // Send key press
        uint8_t report[] = {modifier, 0, keycode, 0, 0, 0, 0, 0};
        inputKeyboard->setValue(report, sizeof(report));
        inputKeyboard->notify();

        delay(20);

        // Release
        uint8_t release[] = {0, 0, 0, 0, 0, 0, 0, 0};
        inputKeyboard->setValue(release, sizeof(release));
        inputKeyboard->notify();

        delay(10);
    }
}

void moveMouse(int8_t x, int8_t y) {
    if (!isConnected || inputMouse == nullptr) {
        Serial.println("Err: Not connected or Mouse not ready.");
        return;
    }

    Serial.printf("Move Mouse: %d, %d\n", x, y);
    uint8_t report[] = {0, (uint8_t)x, (uint8_t)y, 0};
    inputMouse->setValue(report, sizeof(report));
    inputMouse->notify();
}

void mouseButton(uint8_t btn) {
    if (!isConnected || inputMouse == nullptr) {
        Serial.println("Err: Not connected or Mouse not ready.");
        return;
    }
    
    // btn: 1=Left, 2=Right, 4=Middle, 0=Release
    Serial.printf("Mouse Button: %d\n", btn);
    uint8_t report[] = {btn, 0, 0, 0};
    inputMouse->setValue(report, sizeof(report));
    inputMouse->notify();
    
    // Auto-release if it's a click, strictly speaking we might want separate press/release commands
    // But for a simple 'click' command:
    if (btn != 0) {
        delay(15);
        uint8_t release[] = {0, 0, 0, 0};
        inputMouse->setValue(release, sizeof(release));
        inputMouse->notify();
    }
}

// --- SETUP TASK ---
void bleSetupTask(void* parameter) {
    Serial.println("Task: Initializing NimBLE...");

    NimBLEDevice::init("C3-SuperMini-HID");

    // Security - Adjusted for better compatibility
    // Bonding = true, MITM = false, Secure = false
    NimBLEDevice::setSecurityAuth(true, false, false);
    NimBLEDevice::setSecurityIOCap(BLE_HS_IO_NO_INPUT_OUTPUT);

    bleServer = NimBLEDevice::createServer();
    bleServer->setCallbacks(new ServerCallbacks());

    hid = new NimBLEHIDDevice(bleServer);

    hid->setReportMap((uint8_t*)hidReportDescriptor, sizeof(hidReportDescriptor));
    // PnP ID: Source=0x02 (USB), Vendor=0xE502, Product=0xA111, Version=0x0210
    hid->setPnp(0x02, 0xE502, 0xA111, 0x0210);
    hid->setHidInfo(0x00, 0x01);

    inputKeyboard = hid->getInputReport(1);
    inputMouse    = hid->getInputReport(2);

    hid->setBatteryLevel(100);
    hid->startServices();

    NimBLEAdvertising* pAdvertising = NimBLEDevice::getAdvertising();
    pAdvertising->setAppearance(0x03C0); // Keyboard (could also try 0x03C2 Mouse)
    pAdvertising->addServiceUUID(hid->getHidService()->getUUID());
    pAdvertising->enableScanResponse(true); // Enable scan response
    pAdvertising->start();

    Serial.println("Task: Advertising started! Waiting for connection...");

    vTaskDelete(NULL);
}
int buttonToggled = 0;
int serialToggled = 0;

void setup() {
    pinMode(LED_PIN, OUTPUT);
    pinMode(BUTTON_PIN, INPUT_PULLUP);
    digitalWrite(LED_PIN, LED_OFF);

    Serial.begin(115200);

    delay(5000);

    Serial.println("--- ESP32-C3 HID Starting ---");
    Serial.println("Commands:");
    Serial.println("  m <x> <y>     : Move mouse (e.g., m 10 -10)");
    Serial.println("  k <key> [mod] : Press key with optional modifier");
    Serial.println("                  (e.g., k 4 for 'a', k 4 2 for Shift+a)");
    Serial.println("  t <text>      : Type text string (e.g., t Hello World!)");
    Serial.println("  b <btn>       : Click button (1=Left, 2=Right)");
    Serial.println("Modifiers: 1=Ctrl, 2=Shift, 4=Alt, 8=GUI (combinable)");

    // Start BLE in a task
    xTaskCreate(bleSetupTask, "BLE_Setup", 32768, NULL, 1, NULL);
}

void loop() {
    if (digitalRead(BUTTON_PIN) == LOW) {
        if (buttonToggled) {
            Serial.println("Button pressed! - Untoggle");
            buttonToggled = 0;
        } else {
            Serial.println("Button pressed! - Toggle");
            buttonToggled = 1;
        }
        delay(500);
        return;
    }

    if (Serial.available() > 0) {
        String line = Serial.readStringUntil('\n');
        line.trim();

        if (line.length() == 0) return;

        if (line.equals("toggle")) {
            Serial.printf("serialToggled value: %d\n", serialToggled);
            return;
        }
        else if (line.equals("toggle on")) {
            serialToggled = 1;
            Serial.println("serialToggled set to 1");
            return;
        }
        else if (line.equals("toggleOff")) {
            serialToggled = 0;
            Serial.println("serialToggled set to 0");
            return;
        }

        char cmd = line.charAt(0);
        if (cmd == 'm') {
            // format: m 10 20
            int sp1 = line.indexOf(' ');
            int sp2 = line.indexOf(' ', sp1 + 1);
            if (sp1 > 0) {
                String sX = (sp2 > 0) ? line.substring(sp1 + 1, sp2) : line.substring(sp1 + 1);
                String sY = (sp2 > 0) ? line.substring(sp2 + 1) : "0";
                moveMouse((int8_t)sX.toInt(), (int8_t)sY.toInt());
            }
        }
        else if (cmd == 'k') {
            // format: k <key> [modifier]
            int sp1 = line.indexOf(' ');
            int sp2 = line.indexOf(' ', sp1 + 1);
            if (sp1 > 0) {
                String sKey = (sp2 > 0) ? line.substring(sp1 + 1, sp2) : line.substring(sp1 + 1);
                uint8_t modifier = (sp2 > 0) ? (uint8_t)line.substring(sp2 + 1).toInt() : 0;
                sendKey((uint8_t)sKey.toInt(), modifier);
            }
        }
        else if (cmd == 't') {
            // format: t <text>
            int sp1 = line.indexOf(' ');
            if (sp1 > 0) {
                String text = line.substring(sp1 + 1);
                sendText(text.c_str());
            }
        }
        else if (cmd == 'b') {
            // format: b 1
            int sp1 = line.indexOf(' ');
            if (sp1 > 0) {
                String sBtn = line.substring(sp1 + 1);
                mouseButton((uint8_t)sBtn.toInt());
            }
        }
    }


    // Status LED blink only when NOT connected
    if (!isConnected) {
        static unsigned long lastBlink = 0;
        if (millis() - lastBlink > 500) {
            lastBlink = millis();
            digitalWrite(LED_PIN, !digitalRead(LED_PIN));
        }
    } else {
         digitalWrite(LED_PIN, LED_ON); // Solid ON when connected
    }
    delay(10); // Small yield
}