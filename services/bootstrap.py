"""One-shot job run by Docker Compose before everything else: PKI plus a demo OTA release."""
from security import pki, sign_firmware

if __name__ == "__main__":
    pki.main()
    if not (sign_firmware.STORE / "twin.json").exists():
        sign_firmware.publish(b"RainGuard digital twin release 1.1.0\n", "twin", "1.1.0")
        print("published twin 1.1.0 to the OTA store")
