#include "ota.h"

#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <Update.h>
#include <WiFiClientSecure.h>
#include <mbedtls/base64.h>
#include <mbedtls/pk.h>
#include <mbedtls/sha256.h>

#include "config.h"
#include "generated_certs.h"

// Tells the Arduino core not to approve a new image at boot. net.cpp approves it after
// the first successful broker connection; otherwise the bootloader rolls back on reset.
extern "C" bool verifyRollbackLater() { return true; }

namespace ota {

static TaskHandle_t handle = nullptr;
static volatile bool busy = false;

bool requestCheck() {
  if (busy || !handle) return false;
  busy = true;
  xTaskNotifyGive(handle);
  return true;
}

static bool newer(const char* offered, const char* current) {
  int a[3] = {}, b[3] = {};
  if (sscanf(offered, "%d.%d.%d", &a[0], &a[1], &a[2]) != 3) return false;
  sscanf(current, "%d.%d.%d", &b[0], &b[1], &b[2]);
  for (int i = 0; i < 3; i++)
    if (a[i] != b[i]) return a[i] > b[i];
  return false;
}

static bool signatureOk(const String& message, const char* sigB64) {
  uint8_t hash[32], sig[80];
  size_t sigLen = 0;
  if (mbedtls_base64_decode(sig, sizeof sig, &sigLen, (const uint8_t*)sigB64, strlen(sigB64))) return false;
  mbedtls_sha256_ret((const uint8_t*)message.c_str(), message.length(), hash, 0);
  mbedtls_pk_context pk;
  mbedtls_pk_init(&pk);
  const bool ok =
      mbedtls_pk_parse_public_key(&pk, (const uint8_t*)kOtaPublicKey, sizeof kOtaPublicKey) == 0 &&
      mbedtls_pk_verify(&pk, MBEDTLS_MD_SHA256, hash, sizeof hash, sig, sigLen) == 0;
  mbedtls_pk_free(&pk);
  return ok;
}

// Streams the image into the spare slot while hashing it. The slot only becomes
// bootable in Update.end(), which runs after the hash has matched.
static const char* install(HTTPClient& http, size_t size, const char* wantHex) {
  if (http.getSize() != (int)size) return "HASH_MISMATCH";
  if (!Update.begin(size)) return "NO_SPACE";
  mbedtls_sha256_context sha;
  mbedtls_sha256_init(&sha);
  mbedtls_sha256_starts_ret(&sha, 0);
  static uint8_t buf[1024];
  size_t done = 0;
  uint32_t lastData = millis();
  auto* stream = http.getStreamPtr();
  while (done < size && millis() - lastData < 15000) {
    const int n = stream->read(buf, min(sizeof buf, size - done));
    if (n <= 0) { vTaskDelay(pdMS_TO_TICKS(10)); continue; }
    lastData = millis();
    mbedtls_sha256_update_ret(&sha, buf, n);
    if (Update.write(buf, n) != (size_t)n) break;
    done += n;
  }
  uint8_t hash[32];
  mbedtls_sha256_finish_ret(&sha, hash);
  mbedtls_sha256_free(&sha);
  char hex[65];
  for (int i = 0; i < 32; i++) snprintf(hex + 2 * i, 3, "%02x", hash[i]);
  if (done != size) { Update.abort(); return "DOWNLOAD_ERROR"; }
  if (strcmp(hex, wantHex)) { Update.abort(); return "HASH_MISMATCH"; }
  return Update.end() ? "OK" : "FLASH_ERROR";
}

static const char* check() {
  WiFiClientSecure tls;
  tls.setCACert(kCaCert);
  tls.setCertificate(kClientCert);
  tls.setPrivateKey(kClientKey);
  HTTPClient http;
  http.setReuse(false);
  const String base = String("https://") + cfg::kHost + ":" + cfg::kOtaPort + "/";
  if (!http.begin(tls, base + "esp32.json") || http.GET() != HTTP_CODE_OK) return "DOWNLOAD_ERROR";
  JsonDocument m;
  const bool parsed = !deserializeJson(m, http.getString());
  http.end();
  if (!parsed) return "BAD_SIGNATURE";

  const char *target = m["target"] | "", *version = m["version"] | "", *sha = m["sha256"] | "";
  const uint32_t size = m["size"] | 0u;
  if (!signatureOk(String(target) + "|" + version + "|" + size + "|" + sha, m["sig"] | "")) return "BAD_SIGNATURE";
  if (strcmp(target, "esp32")) return "WRONG_TARGET";
  if (!newer(version, RG_VERSION)) return "NOT_NEWER";

  Serial.printf("[ota] installing %s (%u bytes)\n", version, size);
  if (!http.begin(tls, base + "esp32-" + version + ".bin") || http.GET() != HTTP_CODE_OK) return "DOWNLOAD_ERROR";
  const char* r = install(http, size, sha);
  http.end();
  return r;
}

void taskOta(void*) {
  handle = xTaskGetCurrentTaskHandle();
  for (;;) {
    ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
    const char* r = check();
    Serial.printf("[ota] result: %s\n", r);
    OutMsg o = {};
    o.kind = OutKind::Ota;
    o.ts_ms = epochMs();
    strlcpy(o.result, r, sizeof o.result);
    xQueueSend(gOutQ, &o, pdMS_TO_TICKS(1000));
    if (!strcmp(r, "OK")) {
      // Never reboot while the cover is moving.
      for (;;) {
        const rg::CoverState s = getSnapshot().state;
        if (s != rg::CoverState::Extending && s != rg::CoverState::Retracting) break;
        vTaskDelay(pdMS_TO_TICKS(200));
      }
      vTaskDelay(pdMS_TO_TICKS(2000));
      ESP.restart();
    }
    busy = false;
  }
}

}  // namespace ota
