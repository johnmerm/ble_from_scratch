#include "HidCommands.h"
#include "BleHid.h"

bool hidRunCommand(const String& rawLine, Print& log) {
    String line = rawLine;
    line.trim();
    if (line.length() == 0) return false;

    char cmd = line.charAt(0);
    int sp1 = line.indexOf(' ');
    if (sp1 <= 0) return false;
    int sp2 = line.indexOf(' ', sp1 + 1);

    if (cmd == 'm') {
        // format: m <x> <y>
        String sX = (sp2 > 0) ? line.substring(sp1 + 1, sp2) : line.substring(sp1 + 1);
        String sY = (sp2 > 0) ? line.substring(sp2 + 1) : "0";
        bleHid.moveMouse(static_cast<int8_t>(sX.toInt()), static_cast<int8_t>(sY.toInt()));
        log.printf("Mouse move: %d, %d\n", (int)sX.toInt(), (int)sY.toInt());
        return true;
    }
    if (cmd == 'k') {
        // format: k <key> [modifier]
        String sKey = (sp2 > 0) ? line.substring(sp1 + 1, sp2) : line.substring(sp1 + 1);
        uint8_t modifier = (sp2 > 0) ? static_cast<uint8_t>(line.substring(sp2 + 1).toInt()) : 0;
        bleHid.sendKey(static_cast<uint8_t>(sKey.toInt()), modifier);
        log.printf("Key: %d, Mod: 0x%02X\n", (int)sKey.toInt(), modifier);
        return true;
    }
    if (cmd == 'c') {
        // format: c <char> (e.g., c A, c <return>, c Ctrl+a)
        String charStr = line.substring(sp1 + 1);
        bleHid.sendChar(charStr.c_str());
        log.printf("Char: %s\n", charStr.c_str());
        return true;
    }
    if (cmd == 't') {
        // format: t <text>
        String text = line.substring(sp1 + 1);
        bleHid.sendText(text.c_str());
        log.printf("Text: %s\n", text.c_str());
        return true;
    }
    if (cmd == 'b') {
        // format: b <btn>
        uint8_t btn = static_cast<uint8_t>(line.substring(sp1 + 1).toInt());
        bleHid.clickButton(btn);
        log.printf("Button: %d\n", btn);
        return true;
    }
    return false;
}

void hidPrintHelp(Print& out) {
    out.println("Commands:");
    out.println("  c <char>      : Send char (e.g., c A, c <return>, c Ctrl+a)");
    out.println("  t <text>      : Type text string (e.g., t Hello World!)");
    out.println("  m <x> <y>     : Move mouse (e.g., m 10 -10)");
    out.println("  b <btn>       : Click button (1=Left, 2=Right)");
    out.println("  k <key> [mod] : Raw key code (e.g., k 4 for 'a')");
    out.println("Special keys: <return>, <space>, <tab>, <backspace>, <esc>");
    out.println("              <home>, <end>, <up>, <down>, <left>, <right>");
    out.println("              <f1>-<f12>, <delete>, <insert>, <pageup>, <pagedown>");
    out.println("Modifiers: Ctrl+, Shift+, Alt+, Gui+ (combinable)");
}
