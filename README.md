# RainGuard: automatic rain detection and retractable protection system

SE461T Internet of Things, Fall 2026. An ESP32 senses rain, decides on the device with an int8 neural network and moves
a retractable cover. Telemetry goes over MQTT with mutual TLS to a Docker analytics stack. Everything runs in simulation.

## Start it

Needs Docker Desktop only.

```
docker compose up --build
```

On Windows you can double-click `start.bat` instead. `test.bat` runs the tests and `stop.bat` stops everything.

| Open | What it is |
|---|---|
| http://localhost:8080 | Operator console: live cover, commands, weather scenarios, fault injection |
| http://localhost:3000 | Grafana dashboard (no login needed to view) |
| http://localhost:8086 | InfluxDB (`admin` / `rainguard-dev`) |

In the console press **Storm**. After 15 s rain begins and the cover extends. Press **Retract** and the device refuses,
because it is raining. Press **Clear** and the cover retracts 30 s after the last rain.

Stop with `Ctrl+C`; `docker compose down -v` also deletes stored data.

## Run the ESP32 firmware in Wokwi

1. Start the stack once as above. It creates `firmware/include/generated_certs.h`.
2. In VS Code install **PlatformIO IDE** and **Wokwi Simulator** (press F1, *Wokwi: Request a new License*).
3. Open the `firmware` folder in VS Code and press PlatformIO **Build**.
4. Press F1, *Wokwi: Start Simulator*.

| Do this in Wokwi | Expect |
|---|---|
| Turn the rain knob to the middle, DHT22 humidity still 45 % | Class stays CLEAR: a splash, not rain |
| Set humidity to 85 % and lower the light | RAIN, servo turns, blue LED |
| Turn the knob above 75 % for 10 s with dry air | Hard limit extends the cover anyway |
| Turn the knob fully to 0 | "Broken wire": red LED, cover extends |
| Slide **Jam**, then press the yellow button | FAULT after 8 s, buzzer, two retries |
| Hold the button 2 s | Fault cleared, back to AUTO |

The firmware reaches the broker on your PC as `host.wokwi.internal`, which needs Wokwi's private gateway (bundled with
the VS Code extension; Wokwi documents it as a paid-plan feature, so check your licence). Without it the LCD shows `-` and
the node keeps working offline.

## Test and measure

```
docker compose run --rm tests                                      # 67 checks against the running stack
docker compose run --rm tests python -m tools.measure_latency      # command and telemetry latency
docker compose run --rm tests python -m tools.payload_benchmark    # encodings, LoRaWAN airtime
```

Retrain the model (writes `rg_model.h`), with Python 3.12 and g++ on Linux, macOS or WSL:

```
pip install -r services/requirements.txt
python -m ml.train && python -m ml.evaluate && python -m ml.robustness
```

## Publish a signed firmware update

Set `RG_VERSION` to `1.1.0` in `firmware/platformio.ini`, build, then:

```
docker compose run --rm -v "${PWD}/firmware:/firmware:ro" bootstrap python -m security.sign_firmware --target esp32 --version 1.1.0 --file /firmware/.pio/build/esp32dev/firmware.bin
```

Set the version back to `1.0.0`, build and start the simulator, then press **Check for update** in the console.
The digital twin has a signed 1.1.0 release waiting from the first start.

## Layout

```
firmware/     ESP32 application, Wokwi circuit, and lib/rainguard_core (portable C++: features, model, FSM)
ml/           weather generator, training, closed-loop evaluation
services/     digital twin, stream analytics, operator console, shared MQTT code
infra/        Mosquitto, Nginx and Grafana configuration
security/     certificate authority and firmware signing
tools/        latency and payload measurements
tests/        unit, closed-loop, security and system tests
```

The digital twin and the tests load the same `rainguard_core` sources that go into the ESP32 image.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `generated_certs.h: No such file` | Run `docker compose up` once before building the firmware |
| Port already in use | Stop the other program or change the left-hand port in `docker-compose.yml` |
| Certificate errors after deleting `certs/` | `docker compose down`, `docker compose up --build`, then rebuild the firmware |
| Changed `.env` has no effect on InfluxDB | Its password is set on first start only: `docker compose down -v` |
