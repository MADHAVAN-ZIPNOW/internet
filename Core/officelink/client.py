"""Village side: authenticated tunnel to the office plus a local SOCKS5 server.

Browsers can use the SOCKS5 server directly. In full-system mode tun2socks sends
every packet captured by the Wintun adapter to the same server.
"""
import asyncio
import collections
import ipaddress
import logging
import socket
import ssl
import struct
import time

from . import protocol as p
from . import security
from .gateway import run_both

log = logging.getLogger("officelink")

POOL_SIZE = 4
POOL_MAX_AGE = 60
PING_INTERVAL = 3


class TunnelError(Exception):
    pass


class AuthError(TunnelError):
    pass


class Tunnel:
    def __init__(self, pairing: dict, pool_size=POOL_SIZE, timeout=20):
        self.pairing = pairing
        self.timeout = timeout
        self.device_name = ""
        self.last_ok = 0.0  # time of the last answer from the office
        self.attempts = 0  # reconnection attempts
        self.pool_size = pool_size
        self.server_ip = ""
        self.state = "disconnected"  # disconnected | connected | reconnecting
        self.message = ""
        self.latency_ms = None
        self.office_public_ip = ""
        self.sharing = True
        self.up = 0
        self.down = 0
        self.reconnects = 0
        self._context = security.client_context()
        self._pool = collections.deque()
        self._tasks = []
        self._control = None
        self._refill = asyncio.Event()

    async def _dial(self):
        """Open one TLS connection, verify the office and authenticate."""
        writer = None
        try:
            reader, writer = await asyncio.open_connection(
                self.server_ip, self.pairing["port"], ssl=self._context, server_hostname="officelink")
            security.check_fingerprint(writer.get_extra_info("ssl_object"), self.pairing["fingerprint"])
            challenge = await p.read_json(reader)
            device = self.pairing["device"]
            mac = security.auth_mac(self.pairing["key"], str(challenge.get("nonce")), device)
            writer.write(p.pack_json({"device": device, "mac": mac}))
            answer = await p.read_json(reader)
            if not answer.get("ok"):
                raise AuthError("The office rejected this device. Create a new pairing code.")
            self.device_name = str(answer.get("name", self.device_name))
            return reader, writer
        except BaseException:
            if writer:
                writer.close()
            raise

    async def _connect(self):
        return await asyncio.wait_for(self._dial(), self.timeout)

    async def start(self):
        """Raises if the office cannot be reached; afterwards reconnects by itself."""
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(
                self.pairing["host"], self.pairing["port"], family=socket.AF_INET, type=socket.SOCK_STREAM)
            # Resolved once: after full-system routing starts, DNS itself uses the tunnel.
            self.server_ip = infos[0][4][0]
            await self._open_control()
        except ssl.SSLError as exc:
            raise TunnelError(f"Security check failed: {exc}") from exc
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, p.ProtocolError) as exc:
            raise TunnelError(
                f"Cannot reach the office at {self.pairing['host']}:{self.pairing['port']}. "
                "Check that the office app is running and Tailscale is connected.") from exc
        self._tasks = [asyncio.ensure_future(self._control_loop()), asyncio.ensure_future(self._pool_loop())]

    async def stop(self):
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        self._close_control()
        self._clear_pool()
        self.state, self.message, self.latency_ms = "disconnected", "", None

    def _close_control(self):
        if self._control:
            self._control[1].close()
            self._control = None

    def _clear_pool(self):
        while self._pool:
            self._pool.popleft()[1].close()

    async def _ping(self):
        reader, writer = self._control
        started = time.monotonic()
        writer.write(p.pack_json({"ping": started, "rtt": self.latency_ms}))
        await writer.drain()
        pong = await asyncio.wait_for(p.read_json(reader), 10)
        self.latency_ms = round((time.monotonic() - started) * 1000)
        self.last_ok = time.time()
        self.office_public_ip = str(pong.get("public_ip", ""))
        self.sharing = bool(pong.get("sharing", True))

    async def _open_control(self):
        self._control = await self._connect()
        self._control[1].write(p.pack_json({"type": "control"}))
        await self._ping()
        self.state, self.message = "connected", ""

    async def _control_loop(self):
        delay = 1
        while True:
            try:
                if not self._control:
                    self.attempts += 1
                    await self._open_control()
                    self.reconnects += 1
                    self._refill.set()
                    log.info("reconnected")
                delay = 1
                await asyncio.sleep(PING_INTERVAL)
                await self._ping()
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError,
                    p.ProtocolError, TunnelError) as exc:
                if self.state == "connected":
                    log.warning("connection to office lost: %r", exc)
                self.state, self.latency_ms = "reconnecting", None
                self.message = str(exc) if isinstance(exc, AuthError) else ""
                self._close_control()
                self._clear_pool()
                await asyncio.sleep(delay)
                delay = min(delay * 2, 15)

    async def _pool_loop(self):
        """Keeps a few authenticated connections ready so new requests start quickly."""
        while True:
            now = time.monotonic()
            while self._pool and (now - self._pool[0][2] > POOL_MAX_AGE or self._pool[0][0].at_eof()):
                self._pool.popleft()[1].close()
            try:
                while self.state == "connected" and len(self._pool) < self.pool_size:
                    reader, writer = await self._connect()
                    self._pool.append((reader, writer, time.monotonic()))
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, p.ProtocolError, TunnelError):
                await asyncio.sleep(2)
            self._refill.clear()
            try:
                await asyncio.wait_for(self._refill.wait(), 5)
            except asyncio.TimeoutError:
                pass

    async def open(self, request: dict):
        """Return (reader, writer) for a new TCP or UDP stream through the office."""
        while True:
            pooled = None
            while self._pool and pooled is None:
                reader, writer, born = self._pool.popleft()
                if reader.at_eof() or time.monotonic() - born > POOL_MAX_AGE:
                    writer.close()
                else:
                    pooled = reader, writer
            self._refill.set()
            writer = None
            try:
                reader, writer = pooled or await self._connect()
                writer.write(p.pack_json(request))
                await writer.drain()
                answer = await asyncio.wait_for(p.read_json(reader), 25)
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, p.ProtocolError) as exc:
                if writer:
                    writer.close()
                if pooled:
                    continue  # a stale spare connection; try again
                raise TunnelError("unreachable") from exc
            if not answer.get("ok"):
                writer.close()
                raise TunnelError(str(answer.get("error", "refused")))
            return reader, writer

    async def public_ip_through_tunnel(self) -> str:
        """Ask a public service which address it sees: proves traffic leaves from the office."""
        reader, writer = await self.open({"type": "tcp", "host": "api.ipify.org", "port": 80})
        try:
            writer.write(p.frame(b"GET / HTTP/1.1\r\nHost: api.ipify.org\r\nConnection: close\r\n\r\n"))
            await writer.drain()
            body = b""
            while len(body) < 4096:
                data = await asyncio.wait_for(p.read_frame(reader), 15)
                if not data:
                    break
                body += data
            return str(ipaddress.ip_address(body.rsplit(b"\r\n\r\n", 1)[-1].decode().strip()))
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, ValueError, p.ProtocolError) as exc:
            raise TunnelError("The office could not reach the internet") from exc
        finally:
            writer.close()


class _LocalUdp(asyncio.DatagramProtocol):
    def __init__(self, block_quic):
        self.queue = asyncio.Queue(256)
        self.client = None
        self.block_quic = block_quic

    def datagram_received(self, data, addr):
        if self.client is None:
            self.client = addr
        if addr != self.client or len(data) < 4 or data[:3] != b"\0\0\0":
            return
        try:
            host, port, _ = p.unpack_address(data, 3)
        except p.ProtocolError:
            return
        if ":" in host or (self.block_quic and port == 443) or len(data) - 3 > p.MAX_FRAME:
            return  # no IPv6; dropping QUIC makes browsers use TCP, which tunnels better
        if not self.queue.full():
            self.queue.put_nowait(data[3:])

    def error_received(self, exc):
        pass


class SocksServer:
    def __init__(self, tunnel: Tunnel, port=1080, block_quic=True, identify=None):
        self.identify = identify  # (client_port, server_port) -> program path
        self.clients = {}  # program path -> {"count", "last", "destination"}
        self.tunnel = tunnel
        self.port = port
        self.block_quic = block_quic
        self._server = None
        self._writers = set()

    async def start(self):
        # Loopback only: other machines must never be able to use this proxy.
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self):
        if not self._server:
            return
        server, self._server = self._server, None
        server.close()
        for writer in list(self._writers):
            writer.transport.abort()
        await asyncio.wait_for(server.wait_closed(), 10)

    @staticmethod
    def _reply(writer, code, port=0):
        host = "127.0.0.1" if port else "0.0.0.0"
        writer.write(bytes([5, code, 0]) + p.pack_address(host, port))

    async def _handle(self, reader, writer):
        self._writers.add(writer)
        try:
            version, count = await reader.readexactly(2)
            if version != 5:
                return
            await reader.readexactly(count)
            writer.write(b"\x05\x00")
            version, command, _, atyp = await reader.readexactly(4)
            if atyp == p.ATYP_IPV4:
                rest = await reader.readexactly(6)
            elif atyp == p.ATYP_IPV6:
                rest = await reader.readexactly(18)
            elif atyp == p.ATYP_DOMAIN:
                size = await reader.readexactly(1)
                rest = size + await reader.readexactly(size[0] + 2)
            else:
                return self._reply(writer, 8)
            host, port, _ = p.unpack_address(bytes([atyp]) + rest)
            if command == 3:
                await self._udp(reader, writer)
            elif command != 1:
                self._reply(writer, 7)
            elif ":" in host:
                self._reply(writer, 3)  # IPv6 is not carried: apps fall back to IPv4 at once
            else:
                await self._tcp(reader, writer, host, port)
        except (OSError, asyncio.IncompleteReadError, p.ProtocolError, ssl.SSLError) as exc:
            log.debug("local connection ended: %r", exc)
        except TunnelError as exc:
            log.debug("request failed: %s", exc)
        finally:
            self._writers.discard(writer)
            writer.close()

    def _record(self, writer, destination):
        """Note which program's traffic really went through the office."""
        if not self.identify:
            return
        try:
            program = self.identify(writer.get_extra_info("peername")[1], self.port)
        except (OSError, TypeError, ValueError):
            return
        if not program:
            return
        entry = self.clients.setdefault(program, {"count": 0, "last": 0.0, "destination": ""})
        entry.update(count=entry["count"] + 1, last=time.time(), destination=destination)

    async def _tcp(self, reader, writer, host, port):
        try:
            remote_reader, remote_writer = await self.tunnel.open({"type": "tcp", "host": host, "port": port})
        except TunnelError as exc:
            self._reply(writer, {"blocked": 2, "sharing-disabled": 2}.get(str(exc), 5))
            return
        self._reply(writer, 0)
        self._record(writer, f"{host}:{port}")
        tunnel = self.tunnel

        async def upload():
            while True:
                data = await reader.read(p.CHUNK)
                remote_writer.write(p.frame(data))
                await remote_writer.drain()
                if not data:
                    return
                tunnel.up += len(data)

        async def download():
            while True:
                data = await p.read_frame(remote_reader)
                if not data:
                    writer.write_eof()
                    return
                tunnel.down += len(data)
                writer.write(data)
                await writer.drain()

        try:
            await run_both(upload(), download())
        finally:
            remote_writer.close()

    async def _udp(self, reader, writer):
        loop = asyncio.get_running_loop()
        transport, local = await loop.create_datagram_endpoint(
            lambda: _LocalUdp(self.block_quic), local_addr=("127.0.0.1", 0))
        self._reply(writer, 0, transport.get_extra_info("sockname")[1])

        async def relay():
            first = await local.queue.get()
            remote_reader, remote_writer = await self.tunnel.open({"type": "udp"})

            async def upload():
                data = first
                while True:
                    self.tunnel.up += len(data)
                    remote_writer.write(p.frame(data))
                    await remote_writer.drain()
                    data = await local.queue.get()

            async def download():
                while True:
                    data = await p.read_frame(remote_reader)
                    if not data:
                        return
                    self.tunnel.down += len(data)
                    transport.sendto(b"\0\0\0" + data, local.client)

            try:
                await run_both(upload(), download(), linger=0)
            finally:
                remote_writer.close()

        async def until_closed():
            while await reader.read(1024):
                pass

        try:
            await run_both(until_closed(), relay(), linger=0)
        finally:
            transport.close()
