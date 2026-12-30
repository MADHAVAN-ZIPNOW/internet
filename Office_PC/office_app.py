"""OfficeLink Office: run on the office PC to share its internet connection."""
import argparse
import asyncio
import ctypes
import secrets
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Core"))

from officelink import common, security  # noqa: E402
from officelink.common import log  # noqa: E402
from officelink.gateway import Gateway  # noqa: E402

DEFAULTS = {"port": 8765, "bind": "0.0.0.0", "pair_host": "", "allow_lan": False, "sharing": True,
            "autostart": True, "keep_awake": True, "log_level": "INFO", "theme": "dark"}


def tailscale_ip() -> str:
    try:
        out = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.split()
        return out[0] if out else ""
    except (OSError, subprocess.SubprocessError):
        return ""


class Office:
    def __init__(self):
        self.dir = common.data_dir("office")
        self.settings = common.load_json(self.dir / "settings.json", DEFAULTS)
        self.devices = security.load_secret(self.dir / "devices.dat", {})
        self.cert, self.key = self.dir / "gateway.crt", self.dir / "gateway.key"
        if not (self.cert.exists() and self.key.exists()):
            security.make_certificate(self.cert, self.key)
        if not self.settings["pair_host"]:
            self.settings["pair_host"] = tailscale_ip()
        self.gateway = None

    def save(self):
        common.save_json(self.dir / "settings.json", self.settings)
        security.save_secret(self.dir / "devices.dat", self.devices)

    def add_device(self, name: str) -> str:
        device = secrets.token_hex(8)
        self.devices[device] = {"name": name.strip() or "Village laptop", "key": security.new_device_key()}
        self.save()
        log.info("device added: %s", self.devices[device]["name"])
        return device

    def remove_device(self, device: str):
        """Call on the gateway's loop when it is running: it also drops the connections."""
        name = self.devices.get(device, {}).get("name", device)
        if self.gateway:
            self.gateway.revoke(device)
        self.devices.pop(device, None)
        self.save()
        log.info("device removed: %s", name)

    def pairing_code(self, device: str) -> str:
        if not self.settings["pair_host"]:
            raise ValueError("Enter the office address (Tailscale IP) first.")
        return security.encode_pairing(
            self.settings["pair_host"], self.settings["port"], security.fingerprint_of_pem(self.cert),
            device, self.devices[device]["key"])

    async def start(self):
        gateway = Gateway(self.devices, self.cert, self.key, self.settings["bind"],
                          self.settings["port"], self.settings["allow_lan"])
        gateway.sharing = self.settings["sharing"]
        await gateway.start()
        self.gateway = gateway

    async def stop(self):
        gateway, self.gateway = self.gateway, None
        if gateway:
            await gateway.stop()


def keep_awake(on: bool):
    """Stop Windows from sleeping while the gateway runs (the screen may still turn off)."""
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)


async def run_headless(office: Office):
    await office.start()
    keep_awake(True)
    if sys.stdout:
        print(f"Gateway running on port {office.gateway.port}. Ctrl+C to stop.", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await office.stop()


def main():
    parser = argparse.ArgumentParser(description="OfficeLink office gateway")
    parser.add_argument("--headless", action="store_true", help="run without a window")
    parser.add_argument("--add-device", metavar="NAME", help="create a device and print its pairing code")
    parser.add_argument("--host", help="office address to put in pairing codes")
    args = parser.parse_args()
    common.setup_logging("office")
    office = Office()
    if args.host:
        office.settings["pair_host"] = args.host
        office.save()
    if args.add_device:
        print(office.pairing_code(office.add_device(args.add_device)))
    elif args.headless:
        try:
            asyncio.run(run_headless(office))
        except KeyboardInterrupt:
            pass
    else:
        from office_ui import run_gui
        run_gui(office, keep_awake)


if __name__ == "__main__":
    main()
