"""Office side: authenticates village devices and opens internet connections for them.

Connections are ordinary sockets made by this program, so the office PC needs no
NAT, IP forwarding, virtual adapter or administrator rights while running.
"""
import asyncio
import ipaddress
import logging
import secrets
import socket
import time
import urllib.request

from . import protocol as p
from . import security

log = logging.getLogger("officelink")

HANDSHAKE_TIMEOUT = 15
IDLE_POOL_TIMEOUT = 90
UDP_IDLE_TIMEOUT = 120
MAX_CONNECTIONS = 1024
MAX_AUTH_FAILURES = 10  # per source address per minute


def fetch_public_ip() -> str:
    try:
        with urllib.request.urlopen("https://api.ipify.org", timeout=8) as response:
            return str(ipaddress.ip_address(response.read(64).decode().strip()))
    except (OSError, ValueError):
        return ""


class Refused(Exception):
    pass


class _UdpRelay(asyncio.DatagramProtocol):
    def __init__(self, on_datagram):
        self.on_datagram = on_datagram

    def datagram_received(self, data, addr):
        self.on_datagram(data, addr)

    def error_received(self, exc):
        pass  # ICMP "port unreachable" from one destination must not end the stream


class Gateway:
    def __init__(self, devices: dict, cert_path, key_path, host="0.0.0.0", port=8765,
                 allow_lan=False, allow_loopback=False):
        self.devices = devices  # id -> {"name": str, "key": hex}
        self.cert_path, self.key_path = cert_path, key_path
        self.host, self.port = host, port
        self.allow_lan = allow_lan
        self.allow_loopback = allow_loopback  # tests only
        self.sharing = True
        self.public_ip = ""
        self.stats = {}  # id -> counters
        self._server = None
        self._connections = {}  # writer -> device id (None until authenticated)
        self._failures = {}  # ip -> [timestamps]
        self._tasks = set()

    @property
    def running(self):
        return self._server is not None

    def device_stats(self, device: str) -> dict:
        return self.stats.setdefault(device, {
            "up": 0, "down": 0, "streams": 0, "sessions": 0, "address": "", "rtt": None, "seen": 0.0})

    async def start(self):
        context = security.server_context(self.cert_path, self.key_path)
        self._server = await asyncio.start_server(
            self._handle, self.host, self.port, ssl=context, ssl_handshake_timeout=HANDSHAKE_TIMEOUT)
        self.port = self._server.sockets[0].getsockname()[1]
        log.info("gateway listening on %s:%s", self.host, self.port)
        self._spawn(self._refresh_public_ip())

    def _spawn(self, coro):
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _refresh_public_ip(self):
        loop = asyncio.get_running_loop()
        while True:
            self.public_ip = await loop.run_in_executor(None, fetch_public_ip) or self.public_ip
            await asyncio.sleep(300)

    async def stop(self):
        if not self._server:
            return
        server, self._server = self._server, None
        server.close()
        for task in list(self._tasks):
            task.cancel()
        self._drop(lambda device: True)
        await asyncio.wait_for(server.wait_closed(), 10)
        log.info("gateway stopped")

    def _drop(self, predicate):
        for writer, device in list(self._connections.items()):
            if predicate(device):
                writer.transport.abort()

    def set_sharing(self, enabled: bool):
        self.sharing = enabled
        log.info("internet sharing %s", "enabled" if enabled else "disabled")
        if not enabled:
            self._drop(lambda device: True)

    def revoke(self, device: str):
        self.devices.pop(device, None)
        self.stats.pop(device, None)
        self._drop(lambda d: d == device)

    # --- connection handling ----------------------------------------------

    def _too_many_failures(self, ip: str) -> bool:
        recent = [t for t in self._failures.get(ip, []) if time.monotonic() - t < 60]
        self._failures[ip] = recent
        return len(recent) >= MAX_AUTH_FAILURES

    async def _authenticate(self, reader, writer, ip: str):
        nonce = secrets.token_hex(16)
        writer.write(p.pack_json({"v": p.VERSION, "nonce": nonce}))
        hello = await asyncio.wait_for(p.read_json(reader, 1024), HANDSHAKE_TIMEOUT)
        device, mac = str(hello.get("device", "")), str(hello.get("mac", ""))
        entry = self.devices.get(device)
        if entry is None or not secrets.compare_digest(
                mac.encode(), security.auth_mac(entry["key"], nonce, device).encode()):
            self._failures.setdefault(ip, []).append(time.monotonic())
            log.warning("authentication failed from %s", ip)
            await asyncio.sleep(1)
            writer.write(p.pack_json({"ok": False, "error": "auth"}))
            await writer.drain()
            return None
        writer.write(p.pack_json({"ok": True, "name": entry["name"]}))
        return device

    async def _handle(self, reader, writer):
        peer = writer.get_extra_info("peername") or ("?", 0)
        ip = peer[0]
        if len(self._connections) >= MAX_CONNECTIONS or self._too_many_failures(ip):
            writer.transport.abort()
            return
        self._connections[writer] = None
        try:
            device = await self._authenticate(reader, writer, ip)
            if device is None:
                return
            self._connections[writer] = device
            stats = self.device_stats(device)
            stats["address"], stats["seen"] = ip, time.time()
            request = await asyncio.wait_for(p.read_json(reader), IDLE_POOL_TIMEOUT)
            kind = request.get("type")
            if kind == "control":
                await self._control(reader, writer, device, stats)
            elif not self.sharing:
                writer.write(p.pack_json({"ok": False, "error": "sharing-disabled"}))
                await writer.drain()
            elif kind == "tcp":
                await self._tcp(reader, writer, request, stats)
            elif kind == "udp":
                await self._udp(reader, writer, stats)
        except (OSError, asyncio.IncompleteReadError, asyncio.TimeoutError, p.ProtocolError) as exc:
            log.debug("connection from %s ended: %r", ip, exc)
        except Exception:
            log.exception("unexpected error for %s", ip)
        finally:
            self._connections.pop(writer, None)
            writer.close()

    async def _control(self, reader, writer, device, stats):
        stats["sessions"] += 1
        log.info("device %s connected", self.devices[device]["name"])
        try:
            while True:
                message = await asyncio.wait_for(p.read_json(reader), 30)
                rtt = message.get("rtt")
                stats["rtt"] = rtt if isinstance(rtt, (int, float)) else None
                stats["seen"] = time.time()
                writer.write(p.pack_json({"pong": message.get("ping"), "public_ip": self.public_ip,
                                          "sharing": self.sharing}))
                await writer.drain()
        finally:
            stats["sessions"] -= 1
            log.info("device %s disconnected", self.devices.get(device, {}).get("name", device))

    # --- forwarding --------------------------------------------------------

    def allowed(self, ip: str) -> bool:
        """Village devices get the internet, not the office machine or (by default) its LAN."""
        address = ipaddress.ip_address(ip)
        if address.is_loopback:
            return self.allow_loopback
        if address.is_multicast or address.is_unspecified or address.is_link_local:
            return False
        return address.is_global or self.allow_lan

    async def _resolve(self, host: str, port: int, kind) -> str:
        """Resolve at the office and check the address that will really be used."""
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, family=socket.AF_INET, type=kind)
        for info in infos:
            if self.allowed(info[4][0]):
                return info[4][0]
        raise Refused("blocked")

    async def _tcp(self, reader, writer, request, stats):
        try:
            host, port = str(request["host"]), int(request["port"])
            if not 0 < port < 65536:
                raise ValueError
            ip = await asyncio.wait_for(self._resolve(host, port, socket.SOCK_STREAM), 10)
            remote_reader, remote_writer = await asyncio.wait_for(asyncio.open_connection(ip, port), 15)
        except (KeyError, ValueError, OSError, asyncio.TimeoutError, Refused) as exc:
            error = "blocked" if isinstance(exc, Refused) else "unreachable"
            writer.write(p.pack_json({"ok": False, "error": error}))
            await writer.drain()
            return
        writer.write(p.pack_json({"ok": True}))
        stats["streams"] += 1

        async def upload():
            while True:
                data = await p.read_frame(reader)
                if not data:
                    remote_writer.write_eof()
                    return
                stats["up"] += len(data)
                remote_writer.write(data)
                await remote_writer.drain()

        async def download():
            while True:
                data = await remote_reader.read(p.CHUNK)
                writer.write(p.frame(data))
                await writer.drain()
                if not data:
                    return
                stats["down"] += len(data)

        try:
            await run_both(upload(), download())
        finally:
            stats["streams"] -= 1
            remote_writer.close()

    async def _udp(self, reader, writer, stats):
        peers = set()  # only replies from addresses we sent to are passed back

        def received(data, addr):
            if addr[:2] in peers and writer.transport.get_write_buffer_size() < 1_000_000:
                message = p.pack_address(addr[0], addr[1]) + data
                if len(message) <= p.MAX_FRAME:
                    stats["down"] += len(data)
                    writer.write(p.frame(message))

        transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: _UdpRelay(received), local_addr=("0.0.0.0", 0))
        writer.write(p.pack_json({"ok": True}))
        stats["streams"] += 1
        resolved = {}
        try:
            while True:
                message = await asyncio.wait_for(p.read_frame(reader), UDP_IDLE_TIMEOUT)
                host, port, offset = p.unpack_address(message)
                if not port:
                    continue
                if (host, port) not in resolved:
                    if len(resolved) >= 256:
                        resolved.clear()
                    try:
                        resolved[host, port] = await asyncio.wait_for(
                            self._resolve(host, port, socket.SOCK_DGRAM), 10)
                    except (OSError, asyncio.TimeoutError, Refused, ValueError):
                        continue
                target = (resolved[host, port], port)
                peers.add(target)
                stats["up"] += len(message) - offset
                transport.sendto(message[offset:], target)
        finally:
            stats["streams"] -= 1
            transport.close()


async def run_both(first, second, linger=300):
    """Run two relay directions; an error stops both, a clean end lets the other finish."""
    tasks = [asyncio.ensure_future(first), asyncio.ensure_future(second)]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if pending and not any(t.exception() for t in done):
            done2, pending = await asyncio.wait(pending, timeout=linger)
            done |= done2
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
