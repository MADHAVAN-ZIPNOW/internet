"""End-to-end tests over real TLS on this computer. No administrator rights needed."""
import asyncio
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Core"))

from officelink import protocol as p  # noqa: E402
from officelink import security  # noqa: E402
from officelink.client import SocksServer, Tunnel, TunnelError  # noqa: E402
from officelink.gateway import Gateway  # noqa: E402


async def until(predicate, timeout=20):
    end = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.1)


class Echo(asyncio.DatagramProtocol):
    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        self.transport.sendto(b"udp:" + data, addr)


class ProtocolTests(unittest.TestCase):
    def test_address_round_trip(self):
        for host in ("1.2.3.4", "example.com", "2001:db8::1"):
            packed = p.pack_address(host, 443)
            self.assertEqual(p.unpack_address(packed), (host, 443, len(packed)))

    def test_malformed_addresses(self):
        for bad in (b"", b"\x01\x01\x02", b"\x03\x05ab", b"\x09\x00\x00", b"\x04" + b"0" * 4):
            with self.assertRaises(p.ProtocolError):
                p.unpack_address(bad)

    def test_pairing_code(self):
        key, fp = security.new_device_key(), "ab" * 32
        code = security.encode_pairing("100.64.0.1", 8765, fp, "dev", key)
        self.assertEqual(security.decode_pairing(code[:20] + "\n " + code[20:])["key"], key)
        for bad in ("", "hello", code[:-9], "OLT1-e30="):
            with self.assertRaises(ValueError):
                security.decode_pairing(bad)

    def test_secret_storage(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "s.dat"
            security.save_secret(path, {"key": "topsecret"})
            self.assertEqual(security.load_secret(path), {"key": "topsecret"})
            if sys.platform == "win32":
                self.assertNotIn(b"topsecret", path.read_bytes())

    def test_destination_policy(self):
        gateway = Gateway({}, None, None)
        for ip in ("127.0.0.1", "0.0.0.0", "169.254.1.1", "224.0.0.1", "192.168.1.1", "10.0.0.5", "100.72.250.52"):
            self.assertFalse(gateway.allowed(ip), ip)
        self.assertTrue(gateway.allowed("1.1.1.1"))
        gateway.allow_lan = True
        self.assertTrue(gateway.allowed("192.168.1.1"))
        self.assertFalse(gateway.allowed("127.0.0.1"))


class TunnelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        folder = Path(self.folder.name)
        self.cert, self.keyfile = folder / "g.crt", folder / "g.key"
        security.make_certificate(self.cert, self.keyfile)
        self.key = security.new_device_key()
        self.devices = {"dev": {"name": "test", "key": self.key}}
        self.gateway = Gateway(self.devices, self.cert, self.keyfile, "127.0.0.1", 0,
                               allow_loopback=True)
        await self.gateway.start()

        async def echo(reader, writer):
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
            writer.close()

        self.echo = await asyncio.start_server(echo, "127.0.0.1", 0)
        self.echo_port = self.echo.sockets[0].getsockname()[1]
        self.cleanup = []

    async def asyncTearDown(self):
        for item in reversed(self.cleanup):
            await item.stop()
        await self.gateway.stop()
        self.echo.close()
        self.folder.cleanup()

    def pairing(self, **changes):
        base = {"host": "127.0.0.1", "port": self.gateway.port, "device": "dev", "key": self.key,
                "fingerprint": security.fingerprint_of_pem(self.cert)}
        return {**base, **changes}

    async def connected(self):
        tunnel = Tunnel(self.pairing())
        await tunnel.start()
        socks = SocksServer(tunnel, 0)
        await socks.start()
        self.cleanup += [tunnel, socks]
        return tunnel, socks

    async def socks(self, port, command=1, host="127.0.0.1", target=0):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"\x05\x01\x00")
        self.assertEqual(await reader.readexactly(2), b"\x05\x00")
        writer.write(bytes([5, command, 0]) + p.pack_address(host, target))
        reply = await asyncio.wait_for(reader.readexactly(10), 10)
        return reader, writer, reply[1], struct.unpack("!H", reply[8:])[0]

    async def test_tcp_data_and_counters(self):
        tunnel, socks = await self.connected()
        payload = os.urandom(3_000_000)
        reader, writer, code, _ = await self.socks(socks.port, target=self.echo_port)
        self.assertEqual(code, 0)

        async def send():
            writer.write(payload)
            await writer.drain()
            writer.write_eof()

        sender = asyncio.ensure_future(send())
        received = await asyncio.wait_for(reader.read(), 30)
        await sender
        self.assertEqual(received, payload)
        self.assertEqual((tunnel.up, tunnel.down), (len(payload), len(payload)))
        stats = self.gateway.stats["dev"]
        self.assertEqual((stats["up"], stats["down"]), (len(payload), len(payload)))
        self.assertIsNotNone(tunnel.latency_ms)
        writer.close()

    async def test_many_parallel_connections(self):
        _, socks = await self.connected()

        async def one(index):
            reader, writer, code, _ = await self.socks(socks.port, target=self.echo_port)
            self.assertEqual(code, 0)
            writer.write(str(index).encode())
            self.assertEqual(await reader.read(100), str(index).encode())
            writer.close()

        await asyncio.wait_for(asyncio.gather(*(one(i) for i in range(60))), 30)

    async def test_udp(self):
        _, socks = await self.connected()
        loop = asyncio.get_running_loop()
        server, _ = await loop.create_datagram_endpoint(Echo, local_addr=("127.0.0.1", 0))
        got = asyncio.Queue()

        class Client(asyncio.DatagramProtocol):
            def datagram_received(self, data, addr):
                got.put_nowait(data)

        reader, writer, code, relay = await self.socks(socks.port, command=3, host="0.0.0.0")
        self.assertEqual(code, 0)
        client, _ = await loop.create_datagram_endpoint(Client, local_addr=("127.0.0.1", 0))
        target = server.get_extra_info("sockname")[1]
        client.sendto(b"\0\0\0" + p.pack_address("127.0.0.1", target) + b"query", ("127.0.0.1", relay))
        answer = await asyncio.wait_for(got.get(), 10)
        self.assertTrue(answer.endswith(b"udp:query"))
        client.close()
        server.close()
        writer.close()

    async def test_wrong_key_and_unknown_device(self):
        for change in ({"key": security.new_device_key()}, {"device": "nobody"}):
            with self.assertRaisesRegex(TunnelError, "rejected"):
                await Tunnel(self.pairing(**change)).start()

    async def test_wrong_certificate_fingerprint(self):
        with self.assertRaisesRegex(TunnelError, "Security check failed"):
            await Tunnel(self.pairing(fingerprint="00" * 32)).start()

    async def test_blocked_destination_and_ipv6(self):
        _, socks = await self.connected()
        self.gateway.allow_loopback = False
        for host, expected in (("127.0.0.1", 2), ("localhost", 2), ("192.168.1.1", 2), ("2001:db8::1", 3)):
            _, writer, code, _ = await self.socks(socks.port, host=host, target=80)
            self.assertEqual(code, expected, host)
            writer.close()

    async def test_garbage_does_not_break_gateway(self):
        context = security.client_context()
        for junk in (b"\xff\xff" + b"x" * 100, b"\x00\x03abc", b"\x00\x02[]", b"\x00\x00"):
            _, writer = await asyncio.open_connection("127.0.0.1", self.gateway.port, ssl=context)
            writer.write(junk)
            await writer.drain()
            writer.close()
        _, writer = await asyncio.open_connection("127.0.0.1", self.gateway.port)  # not TLS at all
        writer.write(b"GET / HTTP/1.1\r\n\r\n")
        writer.close()
        tunnel, _ = await self.connected()
        self.assertEqual(tunnel.state, "connected")

    async def test_sharing_off_and_revoke(self):
        tunnel, socks = await self.connected()
        self.gateway.set_sharing(False)
        await until(lambda: tunnel.state == "connected" and not tunnel.sharing)
        _, writer, code, _ = await self.socks(socks.port, target=self.echo_port)
        self.assertEqual(code, 2)
        writer.close()
        self.gateway.set_sharing(True)
        self.gateway.revoke("dev")
        await until(lambda: tunnel.state == "reconnecting" and "rejected" in tunnel.message)

    async def test_reconnects_after_gateway_restart(self):
        tunnel, socks = await self.connected()
        port = self.gateway.port
        await self.gateway.stop()
        await until(lambda: tunnel.state == "reconnecting")
        self.gateway = Gateway(self.devices, self.cert, self.keyfile, "127.0.0.1", port, allow_loopback=True)
        await self.gateway.start()
        await until(lambda: tunnel.state == "connected")
        self.assertEqual(tunnel.reconnects, 1)
        reader, writer, code, _ = await self.socks(socks.port, target=self.echo_port)
        self.assertEqual(code, 0)
        writer.write(b"again")
        self.assertEqual(await reader.read(10), b"again")
        writer.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
