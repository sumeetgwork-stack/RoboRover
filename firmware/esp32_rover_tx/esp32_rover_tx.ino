/*
 * RoboRover — Rover-Side ESP32 DevKit V1 Transmitter Bridge
 * Accepts compact telemetry lines from the Raspberry Pi 5 (via USB Serial @ 115200)
 * or Arduino/UART (via Serial1 @ 9600) and transmits them over E220-400T30D (Serial2 @ 9600).
 *
 * Recommended Wiring (Rover ESP32 DevKit V1 <-> E220-400T30D):
 *   E220 VCC -> 5V (VIN)
 *   E220 GND -> GND
 *   E220 TXD -> GPIO 16 (Serial2 RX)
 *   E220 RXD -> GPIO 17 (Serial2 TX)
 *   E220 M0  -> GPIO 18 (LOW = Normal Mode 0)
 *   E220 M1  -> GPIO 19 (LOW = Normal Mode 0)
 *   E220 AUX -> GPIO 4  (Input)
 *
 * Raspberry Pi 5 Connection:
 *   Plug ESP32 USB port into Raspberry Pi 5 USB (appears as /dev/ttyUSB0), OR
 *   wire Pi UART TX/RX to GPIO 26/27 (3.3V TTL).
 *
 * IMPORTANT:
 *   If joystick commands share this E220 frequency, keep joystick packets prefixed
 *   (e.g., "CMD:" / "JOY:") so telemetry and control remain separated.
 */

#include <HardwareSerial.h>

static const int E220_RX_PIN = 16;
static const int E220_TX_PIN = 17;
static const int E220_M0_PIN = 18;
static const int E220_M1_PIN = 19;
static const int E220_AUX_PIN = 4;
static const uint32_t E220_UART_BAUD = 9600;

static const int PI_UART_RX_PIN = 26;
static const int PI_UART_TX_PIN = 27;
static const uint32_t PI_UART_BAUD = 9600;

HardwareSerial PiUart(1);
char usbBuf[256];
size_t usbPos = 0;
char uartBuf[256];
size_t uartPos = 0;

void transmitToLoRa(const char* line) {
  if (line == nullptr || line[0] == '\0') return;
  Serial2.println(line);
}

void pollStream(Stream& src, char* buf, size_t& pos, size_t maxLen) {
  while (src.available() > 0) {
    char c = static_cast<char>(src.read());
    if (c == '\r') continue;
    if (c == '\n') {
      buf[pos] = '\0';
      if (pos > 0) {
        transmitToLoRa(buf);
      }
      pos = 0;
    } else if (pos < maxLen - 1) {
      buf[pos++] = c;
    } else {
      pos = 0;
    }
  }
}

void setup() {
  Serial.begin(115200);   // USB connection from Raspberry Pi 5
  pinMode(E220_M0_PIN, OUTPUT);
  pinMode(E220_M1_PIN, OUTPUT);
  pinMode(E220_AUX_PIN, INPUT);
  digitalWrite(E220_M0_PIN, LOW);
  digitalWrite(E220_M1_PIN, LOW);
  delay(50);

  Serial2.begin(E220_UART_BAUD, SERIAL_8N1, E220_RX_PIN, E220_TX_PIN);
  PiUart.begin(PI_UART_BAUD, SERIAL_8N1, PI_UART_RX_PIN, PI_UART_TX_PIN);
}

void loop() {
  pollStream(Serial, usbBuf, usbPos, sizeof(usbBuf));
  pollStream(PiUart, uartBuf, uartPos, sizeof(uartBuf));
  delay(2);
}
