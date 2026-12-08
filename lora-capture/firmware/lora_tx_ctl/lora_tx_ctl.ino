// Heltec WiFi LoRa 32 V3 — host-controlled LoRa TX for the RF-to-FPGA bench.
//
// Unlike lora_tx.ino (free-running config cycle), this sketch is silent at
// boot and only transmits on command, so a host script can step SF/BW/power
// and count packets. Boot state: idle, -9 dBm, SF7 BW250 Pre8, 868.1 MHz.
//
// Serial 115200, one command per line:
//   CFG <sf> <bw_khz> <pre> <pwr_dbm> [freq_mhz]   apply and echo "CFG OK ..."
//   TX <count> <interval_ms> [payload_len]         send packets; each prints
//                                                  "TXDONE <seq> <ms_since_boot> <state>"
//   STOP                                           abort a TX run
//   STATUS                                         print current config
// Payload: "P<seq>" padded with '.' to payload_len (default 8, max 64).
//
// Hardware: SX1262 NSS=8 DIO1=14 RST=12 BUSY=13, TCXO 1.8 V, DIO2 RF switch.
// Board: heltec:esp32:heltec_wifi_lora_32_V3. Library: RadioLib 7.x.

#include <RadioLib.h>

#define LORA_NSS   8
#define LORA_DIO1  14
#define LORA_RST   12
#define LORA_BUSY  13
#define LORA_CR    5

SX1262 radio = new Module(LORA_NSS, LORA_DIO1, LORA_RST, LORA_BUSY);

static float    cfgFreq = 868.1;
static float    cfgBw   = 250.0;
static uint8_t  cfgSf   = 7;
static uint16_t cfgPre  = 8;
static int8_t   cfgPwr  = -9;

static uint32_t txLeft = 0, txInterval = 0, txLen = 8, txNext = 0, seqNo = 0;
static String   line;

static void printCfg(const char *tag) {
  Serial.printf("%s SF%u BW%.1f Pre%u %d dBm %.3f MHz CR4/%u\n",
                tag, cfgSf, cfgBw, cfgPre, cfgPwr, cfgFreq, LORA_CR);
}

static int applyCfg() {
  int s = radio.setFrequency(cfgFreq);
  if (!s) s = radio.setBandwidth(cfgBw);
  if (!s) s = radio.setSpreadingFactor(cfgSf);
  if (!s) s = radio.setCodingRate(LORA_CR);
  if (!s) s = radio.setPreambleLength(cfgPre);
  if (!s) s = radio.setOutputPower(cfgPwr);
  return s;
}

static void handle(String cmd) {
  cmd.trim();
  if (cmd.length() == 0) return;
  if (cmd.startsWith("CFG")) {
    int sf, pre, pwr; float bw, f = cfgFreq;
    int n = sscanf(cmd.c_str() + 3, "%d %f %d %d %f", &sf, &bw, &pre, &pwr, &f);
    if (n < 4 || sf < 5 || sf > 12 || pre < 6 || pwr < -9 || pwr > 22) {
      Serial.println("CFG ERR args");
      return;
    }
    float oldF = cfgFreq, oldBw = cfgBw; uint8_t oldSf = cfgSf;
    uint16_t oldPre = cfgPre; int8_t oldPwr = cfgPwr;
    cfgSf = sf; cfgBw = bw; cfgPre = pre; cfgPwr = pwr; cfgFreq = f;
    int s = applyCfg();
    if (s) {
      cfgSf = oldSf; cfgBw = oldBw; cfgPre = oldPre; cfgPwr = oldPwr; cfgFreq = oldF;
      applyCfg();
      Serial.printf("CFG ERR radio %d\n", s);
      return;
    }
    printCfg("CFG OK");
  } else if (cmd.startsWith("TX")) {
    unsigned long c, iv, len = 8;
    int n = sscanf(cmd.c_str() + 2, "%lu %lu %lu", &c, &iv, &len);
    if (n < 2 || len < 1 || len > 64) { Serial.println("TX ERR args"); return; }
    txLeft = c; txInterval = iv; txLen = len; txNext = millis();
    Serial.printf("TX OK %lu packets every %lu ms, %lu B\n", c, iv, len);
  } else if (cmd == "STOP") {
    txLeft = 0;
    Serial.println("STOP OK");
  } else if (cmd == "STATUS") {
    printCfg("STATUS");
  } else {
    Serial.println("ERR unknown");
  }
}

void setup() {
  Serial.begin(115200);
  delay(300);
  int s = radio.begin(cfgFreq, cfgBw, cfgSf, LORA_CR,
                      RADIOLIB_SX126X_SYNC_WORD_PRIVATE, cfgPwr, cfgPre, 1.8);
  if (s) {
    Serial.printf("FAIL radio init %d\n", s);
    while (true) delay(1000);
  }
  radio.setDio2AsRfSwitch(true);
  printCfg("READY lora_tx_ctl");
}

void loop() {
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n' || ch == '\r') { handle(line); line = ""; }
    else if (line.length() < 96) line += ch;
  }
  if (txLeft && (int32_t)(millis() - txNext) >= 0) {
    char payload[65];
    int k = snprintf(payload, sizeof(payload), "P%lu", (unsigned long)seqNo);
    while (k < (int)txLen) payload[k++] = '.';
    payload[txLen] = 0;
    int st = radio.transmit(payload);
    Serial.printf("TXDONE %lu %lu %d\n", (unsigned long)seqNo, (unsigned long)millis(), st);
    seqNo++;
    txLeft--;
    txNext = millis() + txInterval;
  }
}
