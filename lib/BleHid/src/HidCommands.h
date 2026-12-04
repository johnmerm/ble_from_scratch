#pragma once
// Line protocol for driving bleHid (used over USB serial by controller.py, and over HTTP by
// combined firmwares such as tqt-hid):
//   c <char>      send one char / special / combo   (c A, c <return>, c Ctrl+a)
//   t <text>      type a string                     (t Hello World!)
//   m <x> <y> [w] move the mouse, optional wheel     (m 10 -10, m 0 0 1 = scroll up)
//   b <btn>       click a button                    (1=Left, 2=Right, 4=Middle)
//   p <btn>       press and hold a button (drag)    (p 1)
//   r             release all held buttons
//   k <key> [mod] raw HID key code + modifier byte  (k 4 = 'a')
//   i             identify: replies "ID <bluetooth name> connected=<0|1>" (used by controller.py
//                 to find the right serial port)
// Commands block while keys are sent, so run them from the loop task.

#include <Arduino.h>

// Runs one command line. Logs what it did to `log`. Returns false for an unknown or malformed line.
bool hidRunCommand(const String& line, Print& log);

// Prints the command summary above.
void hidPrintHelp(Print& out);
