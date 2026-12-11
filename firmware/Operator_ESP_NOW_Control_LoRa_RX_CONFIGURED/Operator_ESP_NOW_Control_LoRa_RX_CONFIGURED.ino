#include <Arduino.h>
#include <WiFi.h>
#include <esp_now.h>
#include <esp_wifi.h>
#include <esp_idf_version.h>
#include <HardwareSerial.h>
#include <string.h>

// ============================================================================
// OPERATOR END (FINAL INTEGRATED FIRMWARE):
//   1. Sends joystick commands to Rover ESP32 over ESP-NOW (Channel 1, STA IF).
//   2. Receives PI,... / telemetry lines from Rover over E220-400T30D LoRa UART.
//   3. Hosts Wi-Fi Access Point "RoboRover_BaseStation" (192.168.4.1, Ch 1).
//   4. Buffers incoming LoRa packets in a 32-slot ring buffer and streams them
//      over TCP Port 9000 to the Windows Control-Room Flask Dashboard.
// ============================================================================

HardwareSerial LoRa(2);

// E220-400T30D Wiring (preserved from tested Operator configuration)
#define LORA_RX 16
#define LORA_TX 17
#define LORA_M0 22
#define LORA_M1 23
#define LORA_AUX 4
#define TX_LED_PIN 2

// Analog Joysticks
#define JOY1_X_PIN 34
#define JOY1_Y_PIN 35
#define JOY2_X_PIN 32
#define JOY2_Y_PIN 33

// ---------------- Wi-Fi Access Point & TCP Bridge Config ----------------
#ifndef AP_SSID
#define AP_SSID "RoboRover_BaseStation"
#endif

#ifndef AP_PASSWORD
#define AP_PASSWORD "RoboRoverBase123"  // Minimum 8 characters
#endif

#ifndef TCP_SERVER_PORT
#define TCP_SERVER_PORT 9000
#endif

static const uint8_t ESPNOW_CHANNEL = 1; // Shared channel for SoftAP + ESP-NOW
static const IPAddress AP_LOCAL_IP(192, 168, 4, 1);
static const IPAddress AP_GATEWAY(192, 168, 4, 1);
static const IPAddress AP_SUBNET(255, 255, 255, 0);

// ---------------- ESP-NOW Joystick Config ----------------
static const uint32_t PACKET_MAGIC = 0x524F5645; // "ROVE"
static const uint32_t JOYSTICK_SEND_INTERVAL_MS = 100;

// Rover ESP32 STA MAC address (must match Rover_ESP_NOW_RX_LoRa_TX_CONFIGURED)
uint8_t ROVER_MAC[6] = {0x1C, 0xC3, 0xAB, 0xA0, 0x73, 0x5C};

typedef struct __attribute__((packed)) {
  uint32_t magic;
  uint32_t sequence;
  uint16_t j1x;
  uint16_t j1y;
  uint16_t j2x;
  uint16_t j2y;
} JoystickPacket;

uint32_t txSequence = 0;
unsigned long lastJoystickSend = 0;

// ---------------- LoRa RX & TCP Ring Buffer ----------------
static const size_t MAX_LORA_LINE = 220;
static const size_t QUEUE_CAPACITY = 32;

char loraRxLine[MAX_LORA_LINE];
size_t loraRxIndex = 0;

String telemetryQueue[QUEUE_CAPACITY];
size_t queueHead = 0;
size_t queueTail = 0;
size_t queueCount = 0;

WiFiServer tcpServer(TCP_SERVER_PORT);
WiFiClient dashboardClient;

void enqueueTelemetry(const char *line) {
  if (line == nullptr || line[0] == '\0') return;
  if (queueCount == QUEUE_CAPACITY) {
    // Drop oldest entry when PC is offline so newest sensor packets are kept
    queueHead = (queueHead + 1) % QUEUE_CAPACITY;
    queueCount--;
  }
  telemetryQueue[queueTail] = String(line);
  queueTail = (queueTail + 1) % QUEUE_CAPACITY;
  queueCount++;
}

bool dequeueTelemetry(String &out) {
  if (queueCount == 0) return false;
  out = telemetryQueue[queueHead];
  queueHead = (queueHead + 1) % QUEUE_CAPACITY;
  queueCount--;
  return true;
}

void printMacAddress() {
  Serial.print(F("Operator ESP32 STA MAC: "));
  Serial.println(WiFi.macAddress());
}

bool startWifiApAndEspNow() {
  // WIFI_AP_STA allows SoftAP (192.168.4.1) and ESP-NOW (STA IF) to coexist on Channel 1
  WiFi.mode(WIFI_AP_STA);
  WiFi.setSleep(false);

  // Lock SoftAP to ESPNOW_CHANNEL (Channel 1), visible SSID, max 4 clients (PC + RPi)
  if (!WiFi.softAP(AP_SSID, AP_PASSWORD, ESPNOW_CHANNEL, 0, 4)) {
    Serial.println(F("ERROR: Could not start Wi-Fi Access Point."));
    return false;
  }
  delay(100);
  WiFi.softAPConfig(AP_LOCAL_IP, AP_GATEWAY, AP_SUBNET);

  if (esp_wifi_set_channel(ESPNOW_CHANNEL, WIFI_SECOND_CHAN_NONE) != ESP_OK) {
    Serial.println(F("ERROR: Could not lock ESP-NOW Wi-Fi channel."));
    return false;
  }

  if (esp_now_init() != ESP_OK) {
    Serial.println(F("ERROR: ESP-NOW initialization failed."));
    return false;
  }

  esp_now_peer_info_t peerInfo = {};
  memcpy(peerInfo.peer_addr, ROVER_MAC, 6);
  peerInfo.channel = ESPNOW_CHANNEL;
  peerInfo.ifidx = WIFI_IF_STA;
  peerInfo.encrypt = false;

  if (esp_now_add_peer(&peerInfo) != ESP_OK) {
    Serial.println(F("ERROR: Could not add rover peer. Check ROVER_MAC."));
    return false;
  }

  tcpServer.begin();
  tcpServer.setNoDelay(true);

  Serial.printf("SoftAP started: SSID=%s | IP=%s | TCP Port=%d | Ch=%u\n",
                AP_SSID,
                WiFi.softAPIP().toString().c_str(),
                TCP_SERVER_PORT,
                ESPNOW_CHANNEL);
  Serial.println(F("ESP-NOW ready; joystick packets will be unicast to rover."));
  return true;
}

void serviceLoRaReceive() {
  while (LoRa.available() > 0) {
    const char c = (char)LoRa.read();

    if (c == '\n') {
      loraRxLine[loraRxIndex] = '\0';
      if (loraRxIndex > 0) {
        Serial.print(F("PI DATA FROM ROVER: "));
        Serial.println(loraRxLine);
        enqueueTelemetry(loraRxLine);
      }
      loraRxIndex = 0;
    } else if (c != '\r') {
      if (loraRxIndex < sizeof(loraRxLine) - 1) {
        loraRxLine[loraRxIndex++] = c;
      } else {
        loraRxIndex = 0; // Discard overlong corrupted fragment
      }
    }
  }
}

void serviceDashboardTcp() {
  if (tcpServer.hasClient()) {
    WiFiClient incoming = tcpServer.available();
    if (dashboardClient && dashboardClient.connected()) {
      dashboardClient.stop();
    }
    dashboardClient = incoming;
    dashboardClient.setNoDelay(true);
    Serial.println(F("[TCP] Control-Room Dashboard connected to 192.168.4.1:9000"));
  }

  if (dashboardClient && dashboardClient.connected()) {
    String pkt;
    while (dequeueTelemetry(pkt)) {
      size_t written = dashboardClient.print(pkt);
      written += dashboardClient.print('\n');
      if (written == 0) {
        dashboardClient.stop();
        break;
      }
    }
  } else if (dashboardClient) {
    dashboardClient.stop();
  }
}

void sendJoystickPacket() {
  JoystickPacket packet;
  packet.magic = PACKET_MAGIC;
  packet.sequence = ++txSequence;
  packet.j1x = (uint16_t)analogRead(JOY1_X_PIN);
  packet.j1y = (uint16_t)analogRead(JOY1_Y_PIN);
  packet.j2x = (uint16_t)analogRead(JOY2_X_PIN);
  packet.j2y = (uint16_t)analogRead(JOY2_Y_PIN);

  const esp_err_t result = esp_now_send(ROVER_MAC,
                                        (const uint8_t *)&packet,
                                        sizeof(packet));
  if (result != ESP_OK) {
    Serial.printf("ESP-NOW send error: %d\n", (int)result);
  } else {
    Serial.printf("ESP-NOW CMD #%lu: %u,%u,%u,%u\n",
                  (unsigned long)packet.sequence,
                  packet.j1x, packet.j1y, packet.j2x, packet.j2y);
    digitalWrite(TX_LED_PIN, !digitalRead(TX_LED_PIN));
  }
}

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);

  pinMode(LORA_M0, OUTPUT);
  pinMode(LORA_M1, OUTPUT);
  pinMode(LORA_AUX, INPUT);
  pinMode(TX_LED_PIN, OUTPUT);
  digitalWrite(TX_LED_PIN, LOW);

  // E220 transparent/normal mode. Both radios must have matching RF settings.
  digitalWrite(LORA_M0, LOW);
  digitalWrite(LORA_M1, LOW);
  delay(100);
  LoRa.begin(9600, SERIAL_8N1, LORA_RX, LORA_TX);

  if (!startWifiApAndEspNow()) {
    Serial.println(F("AP/ESP-NOW setup failed. Check channel and rover MAC."));
  }
  printMacAddress();

  Serial.println(F("Operator ready: ESP-NOW sends joystick; LoRa RX -> TCP 192.168.4.1:9000."));
}

void loop() {
  serviceLoRaReceive();
  serviceDashboardTcp();

  const unsigned long now = millis();
  if (now - lastJoystickSend >= JOYSTICK_SEND_INTERVAL_MS) {
    lastJoystickSend = now;
    sendJoystickPacket();
  }
}
