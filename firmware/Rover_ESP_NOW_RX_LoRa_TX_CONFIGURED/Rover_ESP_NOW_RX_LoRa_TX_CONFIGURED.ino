#include <Arduino.h>
#include <WiFi.h>
#include <esp_now.h>
#include <esp_wifi.h>
#include <esp_idf_version.h>
#include <HardwareSerial.h>
#include <string.h>

// ROVER END:
// - Receives joystick commands from the operator over ESP-NOW.
// - Forwards joystick packets to Mega Serial1 through UART1.
// - Reads Raspberry Pi-originated PI,... lines forwarded by Mega and sends
//   those lines to the operator through the E220 LoRa module.

HardwareSerial LoRa(2);
HardwareSerial ToMega(1);

#define LORA_RX 16
#define LORA_TX 17
#define LORA_M0 25
#define LORA_M1 26
#define LORA_AUX 4
#define RX_LED_PIN 2

// UART between rover ESP32 and Arduino Mega Serial1.
// ESP32 GPIO32 = RX (from Mega TX1 through voltage divider).
// ESP32 GPIO33 = TX (to Mega RX1).
#define TO_MEGA_RX 32
#define TO_MEGA_TX 33

static const uint8_t ESPNOW_CHANNEL = 1;
static const uint32_t PACKET_MAGIC = 0x524F5645; // "ROVE"
static const size_t MAX_PI_LINE = 150;
static const uint8_t LORA_QUEUE_DEPTH = 4;

typedef struct __attribute__((packed)) {
  uint32_t magic;
  uint32_t sequence;
  uint16_t j1x;
  uint16_t j1y;
  uint16_t j2x;
  uint16_t j2y;
} JoystickPacket;

// Set this to 1 after entering the operator ESP32 STA MAC below.
#define ENABLE_CONTROLLER_MAC_FILTER 1
const uint8_t CONTROLLER_MAC[6] = {0x00, 0x70, 0x07, 0x83, 0x5B, 0xF4};

portMUX_TYPE packetMux = portMUX_INITIALIZER_UNLOCKED;
JoystickPacket pendingJoystickPacket;
volatile bool joystickPacketReady = false;

char megaRxLine[MAX_PI_LINE + 1];
size_t megaRxIndex = 0;

char loraQueue[LORA_QUEUE_DEPTH][MAX_PI_LINE + 1];
uint8_t queueHead = 0;
uint8_t queueTail = 0;
uint8_t queueCount = 0;

uint32_t lastAcceptedSequence = 0;
bool haveAcceptedSequence = false;

bool macMatches(const uint8_t *a, const uint8_t *b) {
  return memcmp(a, b, 6) == 0;
}

void printMacAddress() {
  Serial.print(F("Rover ESP32 STA MAC: "));
  Serial.println(WiFi.macAddress());
}

bool startEspNow() {
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  delay(100);

  if (esp_wifi_set_channel(ESPNOW_CHANNEL, WIFI_SECOND_CHAN_NONE) != ESP_OK) {
    Serial.println(F("ERROR: Could not set ESP-NOW Wi-Fi channel."));
    return false;
  }

  if (esp_now_init() != ESP_OK) {
    Serial.println(F("ERROR: ESP-NOW initialization failed."));
    return false;
  }

  return true;
}

void enqueueLoRaLine(const char *line) {
  if (queueCount >= LORA_QUEUE_DEPTH) {
    Serial.println(F("LoRa TX queue full; dropping Pi message."));
    return;
  }

  strncpy(loraQueue[queueTail], line, MAX_PI_LINE);
  loraQueue[queueTail][MAX_PI_LINE] = '\0';
  queueTail = (queueTail + 1) % LORA_QUEUE_DEPTH;
  queueCount++;
}

void receiveMegaLines() {
  while (ToMega.available() > 0) {
    const char c = (char)ToMega.read();

    if (c == '\n') {
      megaRxLine[megaRxIndex] = '\0';
      if (megaRxIndex > 0) {
        // Only Pi-originated messages are sent over LoRa.
        if (strncmp(megaRxLine, "PI,", 3) == 0) {
          enqueueLoRaLine(megaRxLine);
        } else {
          Serial.print(F("Unexpected Mega->ESP32 line: "));
          Serial.println(megaRxLine);
        }
      }
      megaRxIndex = 0;
    } else if (c != '\r') {
      if (megaRxIndex < MAX_PI_LINE) {
        megaRxLine[megaRxIndex++] = c;
      } else {
        megaRxIndex = 0; // Discard an overlong line.
      }
    }
  }
}

void serviceLoRaTransmit() {
  if (queueCount == 0 || digitalRead(LORA_AUX) == LOW) {
    return;
  }

  LoRa.println(loraQueue[queueHead]);
  LoRa.flush();

  Serial.print(F("LoRa TX: "));
  Serial.println(loraQueue[queueHead]);

  queueHead = (queueHead + 1) % LORA_QUEUE_DEPTH;
  queueCount--;
}

void processJoystickPacket() {
  JoystickPacket packet;
  bool ready = false;

  portENTER_CRITICAL(&packetMux);
  if (joystickPacketReady) {
    memcpy(&packet, &pendingJoystickPacket, sizeof(packet));
    joystickPacketReady = false;
    ready = true;
  }
  portEXIT_CRITICAL(&packetMux);

  if (!ready || packet.magic != PACKET_MAGIC) {
    return;
  }

  if (haveAcceptedSequence && packet.sequence == lastAcceptedSequence) {
    return; // Ignore duplicate packet.
  }

  lastAcceptedSequence = packet.sequence;
  haveAcceptedSequence = true;

  char command[80];
  snprintf(command, sizeof(command), "CMD,%u,%u,%u,%u",
           packet.j1x, packet.j1y, packet.j2x, packet.j2y);
  ToMega.println(command);

  digitalWrite(RX_LED_PIN, !digitalRead(RX_LED_PIN));
  Serial.printf("ESP-NOW #%lu -> Mega: %s\n",
                (unsigned long)packet.sequence, command);
}

// ESP-IDF 5.x callback signature (Arduino-ESP32 3.x).
#if ESP_IDF_VERSION_MAJOR >= 5
void onEspNowReceive(const esp_now_recv_info_t *info,
                     const uint8_t *data, int len) {
  if (info == nullptr || data == nullptr || len != (int)sizeof(JoystickPacket)) {
    return;
  }
#if ENABLE_CONTROLLER_MAC_FILTER
  if (!macMatches(info->src_addr, CONTROLLER_MAC)) {
    return;
  }
#endif
  JoystickPacket packet;
  memcpy(&packet, data, sizeof(packet));
  if (packet.magic != PACKET_MAGIC) {
    return;
  }
  portENTER_CRITICAL(&packetMux);
  memcpy(&pendingJoystickPacket, &packet, sizeof(packet));
  joystickPacketReady = true;
  portEXIT_CRITICAL(&packetMux);
}
#else
// ESP-IDF 4.x callback signature (Arduino-ESP32 2.x).
void onEspNowReceive(const uint8_t *mac,
                     const uint8_t *data, int len) {
  if (mac == nullptr || data == nullptr || len != (int)sizeof(JoystickPacket)) {
    return;
  }
#if ENABLE_CONTROLLER_MAC_FILTER
  if (!macMatches(mac, CONTROLLER_MAC)) {
    return;
  }
#endif
  JoystickPacket packet;
  memcpy(&packet, data, sizeof(packet));
  if (packet.magic != PACKET_MAGIC) {
    return;
  }
  portENTER_CRITICAL(&packetMux);
  memcpy(&pendingJoystickPacket, &packet, sizeof(packet));
  joystickPacketReady = true;
  portEXIT_CRITICAL(&packetMux);
}
#endif

void setup() {
  Serial.begin(115200);

  pinMode(LORA_M0, OUTPUT);
  pinMode(LORA_M1, OUTPUT);
  pinMode(LORA_AUX, INPUT);
  pinMode(RX_LED_PIN, OUTPUT);
  digitalWrite(RX_LED_PIN, LOW);

  // E220 transparent/normal mode. Both radios must have matching RF settings.
  digitalWrite(LORA_M0, LOW);
  digitalWrite(LORA_M1, LOW);
  delay(100);
  LoRa.begin(9600, SERIAL_8N1, LORA_RX, LORA_TX);

  ToMega.begin(9600, SERIAL_8N1, TO_MEGA_RX, TO_MEGA_TX);

  if (!startEspNow()) {
    Serial.println(F("ESP-NOW initialization failed."));
    return;
  }
  printMacAddress();

  if (esp_now_register_recv_cb(onEspNowReceive) != ESP_OK) {
    Serial.println(F("ERROR: Could not register ESP-NOW receive callback."));
    return;
  }

  Serial.println(F("Rover ready: ESP-NOW receives joystick; LoRa transmits Pi data."));
  Serial.println(F("Mega UART: ESP32 RX GPIO32, TX GPIO33, 9600 baud."));
}

void loop() {
  processJoystickPacket();
  receiveMegaLines();
  serviceLoRaTransmit();
}
