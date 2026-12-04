#pragma once
// Line protocol for driving bleHid (used over USB serial by controller.py, and over HTTP by
// combined firmwares such as tqt-hid):
//   c <char>      send one char / special / combo   (c A, c <return>, c Ctrl+a)
//   t <text>      type a string                     (t Hello World!)
//   m <x> <y>     move the mouse                    (m 10 -10)
//   b <btn>       click a button                    (1=Left, 2=Right, 4=Middle)
//   k <key> [mod] raw HID key code + modifier byte  (k 4 = 'a')
// Commands block while keys are sent, so run them from the loop task.

#include <Arduino.h>

// Runs one command line. Logs what it did to `log`. Returns false for an unknown or malformed line.
bool hidRunCommand(const String& line, Print& log);

// Prints the command summary above.
void hidPrintHelp(Print& out);
