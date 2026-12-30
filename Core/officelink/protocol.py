"""Wire format. Everything below travels inside TLS.

Every message is a 2-byte big-endian length followed by that many bytes.
  * handshake and control messages: the bytes are a JSON object
  * TCP stream data: raw bytes; a zero-length frame means "no more data"
  * UDP stream data: SOCKS5-style address (type, host, port) + datagram
"""
import asyncio
import ipaddress
import json
import struct

VERSION = 1
MAX_FRAME = 65535
CHUNK = 32 * 1024

ATYP_IPV4 = 1
ATYP_DOMAIN = 3
ATYP_IPV6 = 4


class ProtocolError(Exception):
    pass


def frame(data: bytes) -> bytes:
    if len(data) > MAX_FRAME:
        raise ProtocolError("frame too large")
    return struct.pack("!H", len(data)) + data


async def read_frame(reader: asyncio.StreamReader, limit: int = MAX_FRAME) -> bytes:
    (length,) = struct.unpack("!H", await reader.readexactly(2))
    if length > limit:
        raise ProtocolError("frame too large")
    return await reader.readexactly(length) if length else b""


def pack_json(obj: dict) -> bytes:
    return frame(json.dumps(obj, separators=(",", ":")).encode())


async def read_json(reader: asyncio.StreamReader, limit: int = 4096) -> dict:
    data = await read_frame(reader, limit)
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ProtocolError("malformed message") from exc
    if not isinstance(obj, dict):
        raise ProtocolError("malformed message")
    return obj


def pack_address(host: str, port: int) -> bytes:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        name = host.encode("idna")
        if not 0 < len(name) < 256:
            raise ProtocolError("bad host name")
        return bytes([ATYP_DOMAIN, len(name)]) + name + struct.pack("!H", port)
    atyp = ATYP_IPV4 if ip.version == 4 else ATYP_IPV6
    return bytes([atyp]) + ip.packed + struct.pack("!H", port)


def unpack_address(data: bytes, offset: int = 0):
    """Return (host, port, offset_after_address)."""
    try:
        atyp = data[offset]
        offset += 1
        if atyp in (ATYP_IPV4, ATYP_IPV6):
            size = 4 if atyp == ATYP_IPV4 else 16
            raw = data[offset:offset + size]
            if len(raw) != size:
                raise ProtocolError("truncated address")
            host = str(ipaddress.ip_address(raw))
        elif atyp == ATYP_DOMAIN:
            size = data[offset]
            offset += 1
            raw = data[offset:offset + size]
            if not size or len(raw) != size:
                raise ProtocolError("truncated address")
            host = raw.decode("ascii")
        else:
            raise ProtocolError("unknown address type")
        offset += size
        (port,) = struct.unpack("!H", data[offset:offset + 2])
    except (IndexError, struct.error, UnicodeDecodeError) as exc:
        raise ProtocolError("malformed address") from exc
    return host, port, offset + 2
