"""Read-only checks. Each result is (name, status, detail); status is PASS, FAIL or NOT TESTED.

A check is PASS only if it was really performed just now.
"""
import asyncio
import json
import socket
import subprocess
import urllib.request

from . import routing
from .client import Tunnel, TunnelError
from .gateway import fetch_public_ip

PASS, FAIL, SKIP = "PASS", "FAIL", "NOT TESTED"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run(args, timeout=20) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout,
                              creationflags=NO_WINDOW).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def tailscale_status() -> dict:
    """{running, exit_node, names: {ip: computer name}, online: {ip: bool}}"""
    try:
        data = json.loads(_run(["tailscale", "status", "--json"]))
    except ValueError:
        return {"running": False, "exit_node": False, "names": {}, "online": {}}
    peers = list((data.get("Peer") or {}).values()) + [data.get("Self") or {}]
    names, online = {}, {}
    for peer in peers:
        for ip in peer.get("TailscaleIPs") or []:
            names[ip] = peer.get("HostName", "")
            online[ip] = bool(peer.get("Online"))
    return {"running": data.get("BackendState") == "Running", "exit_node": bool(data.get("ExitNodeStatus")),
            "names": names, "online": online}


def _tailscale_check(status) -> tuple:
    return ("Tailscale connection", PASS if status["running"] else FAIL,
            "Tailscale is connected." if status["running"] else "Tailscale is not running or not signed in.")


def _count(command: str) -> bool:
    """True if a read-only PowerShell query returns at least one item."""
    out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", f"@({command}).Count"], 40)
    return out.isdigit() and int(out) > 0


async def village(controller) -> list:
    loop = asyncio.get_running_loop()
    blocking = lambda func, *args: loop.run_in_executor(None, func, *args)
    results = []
    status = await blocking(tailscale_status)
    results.append(_tailscale_check(status))
    results.append(("Tailscale exit node is off", FAIL if status["exit_node"] else PASS if status["running"] else SKIP,
                    "Exit node is ON: everything already uses the office, so IP tests prove nothing."
                    if status["exit_node"] else "OfficeLink is the only thing that can change your exit."
                    if status["running"] else "Tailscale status unknown."))

    pairing = controller.pairing()
    if not pairing:
        results += [("Office gateway reachable", SKIP, "Not paired yet."), ("TLS and authentication", SKIP,
                                                                           "Not paired yet.")]
    else:
        where = f"{pairing['host']}:{pairing['port']}"
        try:
            await blocking(lambda: socket.create_connection((pairing["host"], pairing["port"]), 8).close())
            reachable = True
        except OSError:
            reachable = False
        results.append(("Office gateway reachable", PASS if reachable else FAIL,
                        f"{where} answers." if reachable else f"No answer from {where}. Is the office app running?"))
        if reachable:
            probe = Tunnel(pairing, pool_size=0, timeout=controller.settings["timeout"])
            try:
                await probe.start()
                results.append(("TLS and authentication", PASS,
                                f"TLS 1.3, certificate matches the pairing code, device accepted "
                                f"({probe.latency_ms} ms)."))
            except TunnelError as exc:
                results.append(("TLS and authentication", FAIL, str(exc)))
            finally:
                await probe.stop()
        else:
            results.append(("TLS and authentication", SKIP, "The gateway could not be reached."))

    tunnel, socks = controller.tunnel, controller.socks
    if socks and tunnel:
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", socks.port)
            writer.write(b"\x05\x01\x00")
            ok = await asyncio.wait_for(reader.readexactly(2), 5) == b"\x05\x00"
            writer.close()
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            ok = False
        results.append(("Local SOCKS5 proxy", PASS if ok else FAIL, f"127.0.0.1:{socks.port}"))
        try:
            seen = await tunnel.public_ip_through_tunnel()
            results.append(("Public IP through tunnel", PASS, f"Internet sees {seen} for tunnel traffic."))
        except TunnelError as exc:
            results.append(("Public IP through tunnel", FAIL, str(exc)))
    else:
        results += [("Local SOCKS5 proxy", SKIP, "Connect first."), ("Public IP through tunnel", SKIP, "Connect first.")]

    vendor = routing.resource_dir() / "vendor"
    version = await blocking(_run, [str(vendor / "tun2socks.exe"), "--version"])
    results.append(("tun2socks program", PASS if version else FAIL,
                    version.splitlines()[0] if version else "Missing or cannot run."))
    wintun = (vendor / "wintun.dll").exists()
    if controller.routed:
        adapter = await blocking(_count, f"Get-NetAdapter -Name '{routing.ADAPTER}' -ErrorAction SilentlyContinue")
        results.append(("Wintun adapter", PASS if adapter else FAIL, "Virtual adapter is present." if adapter
                        else "The virtual adapter is missing."))
        dns = await blocking(_count, "Get-DnsClientNrptRule | Where-Object { $_.Comment -like 'OfficeLink:*' }")
        results.append(("DNS through tunnel", PASS if dns else FAIL,
                        "DNS rule is active." if dns else "DNS rule is missing."))
        six = await blocking(_count, "Get-NetFirewallRule -Group 'OfficeLink' -ErrorAction SilentlyContinue")
        results.append(("IPv6 protection", PASS if six else FAIL,
                        "Public IPv6 is blocked." if six else "The IPv6 block rule is missing."))
    else:
        results.append(("Wintun adapter", SKIP if wintun else FAIL,
                        "File present. The adapter exists only in Full Tunnel." if wintun else "wintun.dll missing."))
        results.append(("DNS through tunnel", SKIP, "Checked only while Full Tunnel is active."))
        results.append(("IPv6 protection", SKIP, "Checked only while Full Tunnel is active."))

    pending = routing.state_file().exists()
    results.append(("Network recovery", PASS if (not pending or controller.routed) else FAIL,
                    "Recovery journal and watcher are armed." if controller.routed and pending else
                    "Unrestored changes exist. Use Settings > Restore network." if pending else
                    "No pending network changes."))
    return results


async def office(app) -> list:
    loop = asyncio.get_running_loop()
    status = await loop.run_in_executor(None, tailscale_status)
    results = [_tailscale_check(status)]
    gateway = app.gateway
    if gateway:
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", gateway.port), 5)
            writer.close()
            results.append(("Gateway listening", PASS, f"Port {gateway.port} accepts connections on this PC."))
        except (OSError, asyncio.TimeoutError):
            results.append(("Gateway listening", FAIL, f"Nothing answers on port {gateway.port}."))
    else:
        results.append(("Gateway listening", FAIL, "The gateway is stopped."))
    ip = await loop.run_in_executor(None, fetch_public_ip)
    results.append(("Office internet", PASS if ip else FAIL, f"Public IP {ip}" if ip else "No internet answer."))
    results.append(("Certificate and key", PASS if app.cert.exists() and app.key.exists() else FAIL,
                    "Gateway certificate is present."))
    results.append(("Paired devices", PASS if app.devices else SKIP,
                    f"{len(app.devices)} device(s) can authenticate." if app.devices else "No device added yet."))
    online = gateway and any(s["sessions"] for s in list(gateway.stats.values()))
    results.append(("Village connection", PASS if online else SKIP,
                    "A village device is connected now." if online else "No village device is connected."))
    results.append(("Reachable from village laptop", SKIP, "Run Diagnostics on the village laptop."))
    return results
