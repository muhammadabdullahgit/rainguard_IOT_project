# Threat model

STRIDE applied to each boundary. "Test" names the automated check that proves the control.

| Threat | Example | Control | Test |
|---|---|---|---|
| Spoofing | Rogue client joins the broker | Mutual TLS, private CA, no plain listener | `test_client_without_certificate_is_refused`, `test_certificate_from_another_ca_is_refused` |
| Tampering | Modified firmware image | ECDSA P-256 signature over target, version, size and hash | `test_any_changed_field_breaks_the_signature`, `test_tampered_image_is_refused` |
| Tampering | Old, vulnerable firmware offered again | Version must increase | `test_downgrade_is_refused` |
| Repudiation | "I never sent that command" | Every command has an id, an acknowledgement and a stored record | `test_command_round_trip_and_replay` |
| Information disclosure | Telemetry read on the network | TLS 1.2 or later on MQTT and OTA | TLS-only listeners |
| Denial of service | Captured command replayed | 30 s freshness window and duplicate-id cache | `test_command_round_trip_and_replay` |
| Denial of service | Broker or Internet down | Decisions are made on the device; messages are buffered | `test_outage_is_buffered_and_replayed` |
| Elevation of privilege | One device controls another | Per-certificate topic ACL | `test_acl_stops_one_device_writing_as_another` |

## Known gaps

- The device key sits in flash. Real hardware needs ESP32 flash encryption and secure boot, or a secure element.
- There is no certificate revocation list. Removing a device means re-issuing the CA or adding `crlfile` to Mosquitto.
- The Arduino core is built without certificate date checks, so the ESP32 does not notice an expired server certificate.
- If SNTP is unavailable the ESP32 still connects, but rejects every cloud command as `STALE`.
- The console has no login. Compose binds it to 127.0.0.1.
- Grafana shows dashboards to anonymous local viewers. Compose binds it to 127.0.0.1.
- Development passwords are defaults in `docker-compose.yml`. Set your own in `.env`.

## Privacy

The system records weather and cover state only: no camera, microphone, location or name. Cover use can still hint at
whether someone is home, so raw data expires after 30 days and stays on the owner's own server.
