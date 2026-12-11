/*
 * RoboRover — Control-Room Base Station ESP32 DevKit V1 Firmware
 * Bridges E220-400T30D LoRa UART telemetry to Windows PC over Wi-Fi AP + TCP.
 *
 * Recommended ESP32 DevKit V1 <-> E220-400T30D Wiring:
 *   E220 VCC -> 5V (VIN)   [E220-400T30D 1W requires 5V rail, >=500mA]
 *   E220 GND -> GND
 *   E220 TXD -> GPIO 16    (ESP32 Serial2 RX)
 *   E220 RXD -> GPIO 17    (ESP32 Serial2 TX)       
 *   E220 M0  -> GPIO 18    (Driven LOW = Normal Mode 0)
 *   E220 M1  -> GPIO 19    (Driven LOW = Normal Mode 0)
 *   E220 AUX -> GPIO 4     (Input: module ready/busy indicator)
 *
 * Design Guarantees:
 *   - Receive-only on LoRa UART (never transmits over RF, zero joystick interference)
 *   - Independent E220 UART reception even while Windows PC is disconnected
 *   - Circular ring buffer retains latest 32 packets across temporary PC disconnects
 */

#include <WiFi.h>
#include <HardwareSerial.h>

// ---------------- Configurable Wi-Fi AP Settings ----------------
#ifndef AP_SSID
#define AP_SSID "RoboRover_BaseStation"
#endif

#ifndef AP_PASSWORD
#define AP_PASSWORD "RoboRoverBase123"  // Change before field deployment (>= 8 chars)
#endif

#ifndef TCP_SERVER_PORT
#define TCP_SERVER_PORT 9000
#endif

static const IPAddress AP_LOCAL_IP(192, 168, 4, 1);
static const IPAddress AP_GATEWAY(192, 168, 4, 1);
static const IPAddress AP_SUBNET(255, 255, 255, 0);

// ---------------- E220-400T30D UART & Control Pins ----------------
static const int E220_RX_PIN = 16;
static const int E220_TX_PIN = 17;
static const int E220_M0_PIN = 18;
static const int E220_M1_PIN = 19;
static const int E220_AUX_PIN = 4;
static const uin   t2_t E220_UART_BAUD = 9600;

// ---------------- Packet Buffering & Framing ----------------
static const size_t MAX_LINE_LEN = 512;
static const size_t QUEUE_CAPACITY = 32;

String packetQueue[QUEUE_CAPACITY];
size_t queueHead = 0;
size_t queueTail = 0;
size_t queueCount = 0;

char lineBuf[MAX_LINE_LEN];
size_t linePos = 0;

WiFiServer tcpServer(TCP_SERVER_PORT);
WiFiClient pcClient;

void enqueuePacket(const String& pkt) {
  if (queueCount == QUEUE_CAPACITY) {
    // Overwrite oldest entry when buffer is full so newest telemetry survives
    queueHead = (queueHead + 1) % QUEUE_CAPACITY;
    queueCount--;
  }
  packetQueue[queueTail] = pkt;
  queueTail = (queueTail + 1) % QUEUE_CAPACITY;
  queueCount++;
}

bool dequeuePacket(String& out) {
  if (queueCount == 0) return false;
  out = packetQueue[queueHead];
  queueHead = (queueHead + 1) % QUEUE_CAPACITY;
  queueCount--;
  return true;
}

bool isValidTelemetryFraming(const char* s, size_t len) {
  if (len < 3) return false;
  // Ignore obvious joystick control prefixes if sharing transparent channel
  if (strncmp(s, "CMD:", 4) == 0 || strncmp(s, "JOY:", 4) == 0 || strncmp(s, "CTRL:", 5) == 0) {
    return false;
  }
  // Require printable ASCII framing
  for (size_t i = 0; i < len; i++) {
    unsigned char c = static_cast<unsigned char>(s[i]);
    if (c < 0x20 || c > 0x7E) {
      return false;
    }
  }
  return true;
}

void readE220Uart() {
  while (Serial2.available() > 0) {
    int raw = Serial2.read();
    if (raw < 0) break;
    char ch = static_cast<char>(raw);

    if (ch == '\r') {
      continue;
    }

    if (ch == '\n') {
      lineBuf[linePos] = '\0';
      if (isValidTelemetryFraming(lineBuf, linePos)) {
        enqueuePacket(String(lineBuf));
      }
      linePos = 0;
    } else {
      if (linePos < MAX_LINE_LEN - 1) {
        lineBuf[linePos++] = ch;
      } else {
        // Overflow guard: discard corrupted oversized fragment
        linePos = 0;
      }
    }
  }
}

void serviceTcpClient() {
  if (tcpServer.hasClient()) {
    WiFiClient incoming = tcpServer.available();
    if (pcClient && pcClient.connected()) {
      pcClient.stop();
    }
    pcClient = incoming;
    pcClient.setNoDelay(true);
    Serial.println("[ESP32-AP] Control-room PC TCP client connected.");
  }

  if (pcClient && pcClient.connected()) {
    String pkt;
    while (dequeuePacket(pkt)) {
      size_t written = pcClient.print(pkt);
      written += pcClient.print('\n');
      if (written == 0) {
        pcClient.stop();
        break;
      }
    }
  } else if (pcClient) {
    pcClient.stop();
  }
}

void setup() {
  Serial.begin(115200);
  delay(200);

  // Configure E220-400T30D into Normal Transparent Mode (M0=LOW, M1=LOW)
  pinMode(E220_M0_PIN, OUTPUT);
  pinMode(E220_M1_PIN, OUTPUT);
  pinMode(E220_AUX_PIN, INPUT);
  digitalWrite(E220_M0_PIN, LOW);
  digitalWrite(E220_M1_PIN, LOW);
  delay(50);

  Serial2.begin(E220_UART_BAUD, SERIAL_8N1, E220_RX_PIN, E220_TX_PIN);

  WiFi.mode(WIFI_AP);
  WiFi.softAPConfig(AP_LOCAL_IP, AP_GATEWAY, AP_SUBNET);
  bool apOk = WiFi.softAP(AP_SSID, AP_PASSWORD);

  tcpServer.begin();
  tcpServer.setNoDelay(true);

  Serial.println("====================================================");
  Serial.println("  RoboRover Control-Room ESP32 AP + E220 Bridge");
  Serial.printf("  AP SSID:   %s (%s)\n", AP_SSID, apOk ? "STARTED" : "FAILED");
  Serial.printf("  AP IP:     %s\n", WiFi.softAPIP().toString().c_str());
  Serial.printf("  TCP Port:  %d\n", TCP_SERVER_PORT);
  Serial.printf("  E220 UART: %lu baud (RX=%d, TX=%d)\n",
                static_cast<unsigned long>(E220_UART_BAUD), E220_RX_PIN, E220_TX_PIN);
  Serial.println("====================================================");
}

void loop() {
  readE220Uart();
  serviceTcpClient();
  delay(2);
}
