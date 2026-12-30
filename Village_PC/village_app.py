"""OfficeLink Village: run on the village laptop to use the office internet."""
import argparse
import asyncio
import ctypes
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Core"))

from officelink import apps, common, routing, security  # noqa: E402
from officelink.client import SocksServer, Tunnel, TunnelError  # noqa: E402
from officelink.common import human_bytes, log  # noqa: E402
from officelink.gateway import fetch_public_ip  # noqa: E402

DEFAULTS = {"socks_port": 1080, "mode": "apps", "block_quic": True, "auto_reconnect": True, "timeout": 20,
            "launch_on_connect": False, "connect_on_start": False, "dns": "1.1.1.1,8.8.8.8", "log_level": "INFO",
            "theme": "dark"}


class Village:
    def __init__(self):
        self.dir = common.data_dir("village")
        self.settings = common.load_json(self.dir / "settings.json", DEFAULTS)
        self.selection = apps.Selection(self.dir / "apps.json")
        self.tunnel = None
        self.socks = None
        self.full = routing.FullTunnel(self.dir)
        self.routed = False
        self.exit_ip = ""
        self.connected_since = 0.0
        self.note = ""
        self._watch = None
        self._guard = None
        self._closing = asyncio.Lock()

    def save_settings(self):
        common.save_json(self.dir / "settings.json", self.settings)

    def pairing(self):
        return security.load_secret(self.dir / "pairing.dat")

    def pair(self, code: str):
        security.save_secret(self.dir / "pairing.dat", security.decode_pairing(code))
        log.info("pairing code saved")

    def forget_pairing(self):
        (self.dir / "pairing.dat").unlink(missing_ok=True)
        log.info("pairing removed")

    def launch(self, path: str) -> str:
        """Start one program through the tunnel."""
        if not self.socks:
            raise ValueError("Connect first.")
        message = apps.launch(path, self.socks.port, self.dir / "profiles")
        log.info("application: %s", message)
        return message

    async def connect(self, mode: str):
        pairing = self.pairing()
        if not pairing:
            raise TunnelError("Paste the pairing code from the office PC first.")
        await self.disconnect()
        loop = asyncio.get_running_loop()
        try:
            if mode == "full":
                await loop.run_in_executor(None, self.full.preflight)
            self.note = "Contacting the office..."
            self.tunnel = Tunnel(pairing, timeout=self.settings["timeout"])
            await self.tunnel.start()
            self.socks = SocksServer(self.tunnel, self.settings["socks_port"], self.settings["block_quic"],
                                     identify=apps.owner_of_connection if mode != "full" else None)
            try:
                await self.socks.start()
            except OSError as exc:
                raise TunnelError(f"Local port {self.settings['socks_port']} is already in use.") from exc
            self.note = "Checking the tunnel..."
            self.exit_ip = await self.tunnel.public_ip_through_tunnel()  # before touching any route
            if mode == "full":
                self.note = "Changing Windows routing..."
                self.routed = True
                dns = self.settings["dns"]
                extra = [dns] if dns != DEFAULTS["dns"] else []
                applying = loop.run_in_executor(None, self.full.start, self.tunnel.server_ip, self.socks.port, *extra)
                try:
                    await asyncio.shield(applying)
                except asyncio.CancelledError:
                    await asyncio.wait([applying])  # never leave a half-applied change behind
                    raise
                await self._verify_routing()
                self._watch = asyncio.ensure_future(self._watch_adapter())
                self.note = "All traffic goes through the office."
            else:
                self.note = "Launch apps from the Applications page. Only those use the office."
            self.connected_since = time.time()
            self._guard = asyncio.ensure_future(self._no_reconnect_guard())
            log.info("connected (%s mode), office exit %s", mode, self.exit_ip)
        except BaseException as exc:
            log.warning("connection failed: %s", exc or type(exc).__name__)
            await self.disconnect()
            raise

    async def _no_reconnect_guard(self):
        """With automatic reconnection off, a lost connection ends the session."""
        while self.tunnel:
            await asyncio.sleep(1)
            if not self.settings["auto_reconnect"] and self.tunnel and self.tunnel.state == "reconnecting":
                asyncio.ensure_future(self._drop_lost_session())
                return

    async def _drop_lost_session(self):
        await self.disconnect()
        self.note = self.note or "The office connection was lost. Automatic reconnect is off."

    async def _verify_routing(self):
        """An ordinary request (no proxy settings) must now leave from the office."""
        self.note = "Verifying..."
        loop = asyncio.get_running_loop()
        for _ in range(4):
            await asyncio.sleep(1.5)
            seen = await loop.run_in_executor(None, fetch_public_ip)
            if seen == self.exit_ip and self.tunnel.state == "connected":
                return
        raise TunnelError("Traffic did not go through the office, so routing was rolled back.")

    async def _watch_adapter(self):
        while self.full.alive:
            await asyncio.sleep(1)
        log.error("tun2socks stopped unexpectedly")
        problem = await asyncio.get_running_loop().run_in_executor(None, self.full.stop)
        self.routed = False
        self.note = problem or "The virtual adapter stopped. Normal networking was restored; press Connect again."

    async def disconnect(self):
        async with self._closing:
            if self._watch:
                self._watch.cancel()
                self._watch = None
            if self._guard:
                self._guard.cancel()
                self._guard = None
            was_connected, self.connected_since = self.connected_since, 0.0
            problem = None
            if self.routed or self.full.process:
                problem = await asyncio.get_running_loop().run_in_executor(None, self.full.stop)
                self.routed = False
            if self.socks:
                await self.socks.stop()
                self.socks = None
            if self.tunnel:
                await self.tunnel.stop()
                self.tunnel = None
            self.exit_ip, self.note = "", problem or ""
            if was_connected:
                log.info("disconnected")

    def recover(self):
        """Undo routing left over from a crash or power cut."""
        self.full.recover()


def relaunch_as_admin() -> bool:
    common.release_instance("Village")  # or the elevated copy sees "already running"
    if getattr(sys, "frozen", False):
        exe, params = sys.executable, ""
    else:
        exe, params = sys.executable.replace("python.exe", "pythonw.exe"), f'"{Path(__file__).resolve()}"'
    if ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1) > 32:
        return True
    common.single_instance("Village")  # elevation was cancelled; we stay open
    return False


async def run_headless(village: Village, mode: str, seconds: float):
    def say(text):
        if sys.stdout:
            print(text, flush=True)

    await village.connect(mode)
    say(f"connected: exit ip {village.exit_ip}, latency {village.tunnel.latency_ms} ms, "
        f"socks 127.0.0.1:{village.socks.port}")
    try:
        started = time.monotonic()
        while not seconds or time.monotonic() - started < seconds:
            await asyncio.sleep(1)
    finally:
        say(f"sent {human_bytes(village.tunnel.up)}, received {human_bytes(village.tunnel.down)}")
        await village.disconnect()


def main():
    parser = argparse.ArgumentParser(description="OfficeLink village client")
    parser.add_argument("--pair", metavar="CODE", help="save the pairing code and exit")
    parser.add_argument("--headless", action="store_true", help="run without a window")
    parser.add_argument("--mode", choices=("apps", "full"), default="apps", help="headless mode")
    parser.add_argument("--seconds", type=float, default=0, help="headless: disconnect after this long")
    parser.add_argument("--restore-network", action="store_true", help="undo routing and exit")
    args = parser.parse_args()
    common.setup_logging("village")
    village = Village()
    if args.headless:
        village.recover()
    if args.restore_network:
        if not routing.is_admin():
            sys.exit("Run as administrator to restore the network.")
        sys.exit(village.full.stop())
    elif args.pair:
        village.pair(args.pair)
    elif args.headless:
        try:
            asyncio.run(run_headless(village, args.mode, args.seconds))
        except TunnelError as exc:
            sys.exit(str(exc))
        except KeyboardInterrupt:
            pass
    else:
        from village_ui import run_gui
        run_gui(village, relaunch_as_admin)


if __name__ == "__main__":
    main()
