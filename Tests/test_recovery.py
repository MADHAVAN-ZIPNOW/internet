"""Network recovery tests: successful connection, failures, disconnect, crash and reboot.

The PowerShell tests run the real scripts against a simulated network (fake_windows.ps1).
They do NOT prove behaviour on a real adapter; see Documentation/TEST_REPORT.md.
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
sys.path[:0] = [str(ROOT / "Core"), str(ROOT / "Village_PC")]

import village_app  # noqa: E402
from officelink import routing, security  # noqa: E402
from officelink.client import Tunnel, TunnelError  # noqa: E402
from officelink.gateway import Gateway  # noqa: E402

OWNER = 4242
NETWORK_KEYS = ("adapters", "routes", "nrpt", "firewall", "tasks")


def initial_world():
    def adapter(guid, index, addresses, dns4):
        return {"guid": guid, "index": index, "metric": 5, "defaultMetric": 5, "autoMetric": "Enabled",
                "dhcp": "Enabled", "addresses": addresses, "dns4": dns4, "dns6": []}

    return {
        "boot": "2026-12-30T08:00:00", "alive": {str(OWNER): "2026-12-30T09:00:00"},
        "mutations": 0, "failAt": 0, "failOn": "", "watchers": [],
        "adapters": {
            "OfficeLink": adapter("{aaaa}", 20, [{"address": "169.254.7.7", "prefix": 16}], []),
            "Wi-Fi": adapter("{bbbb}", 7, [{"address": "192.168.1.50", "prefix": 24}], ["9.9.9.9"]),
        },
        # Settings belonging to the user or other software. They must survive everything.
        "routes": [{"prefix": "0.0.0.0/0", "index": 7, "nextHop": "192.168.1.1"},
                   {"prefix": "0.0.0.0/1", "index": 33, "nextHop": "10.8.0.1"}],
        "nrpt": [{"Name": "corp", "Comment": "Company VPN"}, {"Name": "mine", "Comment": "OfficeLink backup server"}],
        "firewall": [{"Name": "user-rule", "DisplayName": "My rule", "Group": "OfficeLink", "Direction": "Outbound"},
                     {"Name": "gateway", "DisplayName": "OfficeLink Gateway", "Group": "OfficeLink Gateway",
                      "Direction": "Inbound"}],
        "tasks": [],
    }


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class ScriptRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.world_file = Path(self.folder.name) / "world.json"
        self.state_dir = Path(self.folder.name) / "state"
        self.state_file = self.state_dir / "state.json"
        self.before = initial_world()
        self.save(self.before)

    def save(self, world):
        tmp = self.world_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(world), encoding="utf-8")
        for _ in range(100):
            try:
                return os.replace(tmp, self.world_file)
            except PermissionError:
                time.sleep(0.02)

    def world(self):
        return json.loads(self.world_file.read_text(encoding="utf-8-sig"))

    def change(self, **values):
        self.save({**self.world(), **values})

    def command(self, script, args):
        env = {**os.environ, "OL_TEST_ARGS": json.dumps({"StateDir": str(self.state_dir), **args})}
        return (["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                 str(TESTS / "fake_windows.ps1"), "-World", str(self.world_file), "-Script", script], env)

    def run_script(self, script, **args):
        command, env = self.command(script, args)
        return subprocess.run(command, env=env, capture_output=True, text=True, timeout=90)

    def up(self, server="203.0.113.9"):
        return self.run_script("route_up.ps1", ServerIp=server, OwnerPid=OWNER)

    def down(self, **args):
        return self.run_script("route_down.ps1", **args)

    def assert_restored(self):
        now = self.world()
        for key in NETWORK_KEYS:
            expected, actual = self.before[key], now[key]
            if key == "adapters":
                for name in expected:
                    for setting, value in expected[name].items():
                        self.assertEqual(actual[name][setting] or [], value or [], f"{name}.{setting}")
            else:
                self.assertEqual(actual or [], expected, key)
        self.assertFalse(self.state_file.exists(), "state file left behind")

    def test_successful_connection_journals_originals(self):
        result = self.up()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        world = self.world()
        adapter = world["adapters"]["OfficeLink"]
        self.assertEqual((adapter["metric"], adapter["dns4"]), (1, ["1.1.1.1", "8.8.8.8"]))
        added = [r for r in world["routes"] if r not in self.before["routes"]]
        self.assertEqual(sorted(r["prefix"] for r in added), ["0.0.0.0/1", "128.0.0.0/1", "203.0.113.9/32"])
        self.assertEqual(len(world["nrpt"]), 3)
        self.assertEqual(len(world["firewall"]), 3)
        self.assertEqual(world["tasks"][0]["user"], "SYSTEM")
        self.assertIn("-IfStale", world["tasks"][0]["arguments"])
        self.assertIn(f"-OwnerPid {OWNER}", world["watchers"][0])
        state = json.loads(self.state_file.read_text(encoding="utf-8-sig"))
        self.assertEqual(state["adapter"]["metric"], 5)
        self.assertEqual(state["adapter"]["autoMetric"], "Enabled")
        self.assertEqual(state["adapter"]["addresses"][0]["address"], "169.254.7.7")

    def test_disconnect_restores_and_is_repeatable(self):
        self.assertEqual(self.up().returncode, 0)
        for _ in range(3):
            result = self.down()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assert_restored()

    def test_static_adapter_settings_come_back(self):
        adapter = self.before["adapters"]["OfficeLink"]
        adapter.update(metric=42, autoMetric="Disabled", dhcp="Disabled", dns4=["10.1.1.1"], dns6=["fd00::1"])
        self.save(self.before)
        self.assertEqual(self.up().returncode, 0)
        self.assertEqual(self.down().returncode, 0)
        self.assert_restored()

    def test_down_without_a_session_changes_nothing(self):
        self.assertEqual(self.down().returncode, 0)
        self.assertEqual(self.world()["mutations"], 0)

    def test_failure_at_every_step_rolls_back(self):
        self.assertEqual(self.up().returncode, 0)
        steps = self.world()["mutations"]
        self.assertEqual(self.down().returncode, 0)
        self.assertGreaterEqual(steps, 9)
        for step in range(1, steps + 1):
            with self.subTest(failing_step=step):
                self.save({**self.before, "failAt": step})
                result = self.up()
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assert_restored()

    def test_existing_host_route_is_never_removed(self):
        self.before["routes"].append({"prefix": "203.0.113.9/32", "index": 7, "nextHop": "192.168.1.1"})
        self.save(self.before)
        self.assertEqual(self.up().returncode, 0)
        self.assertEqual(self.down().returncode, 0)
        self.assert_restored()

    def test_reboot_recovery(self):
        self.assertEqual(self.up().returncode, 0)
        world = self.world()
        # After a restart: memory-only routes and the virtual adapter are gone, the DNS
        # rule and firewall block persist, and no program from before is running.
        world["routes"] = copy.deepcopy(self.before["routes"])
        del world["adapters"]["OfficeLink"]
        del self.before["adapters"]["OfficeLink"]
        world.update(boot="2026-12-31T07:00:00", alive={})
        self.save(world)
        result = self.down(IfStale=True)  # what the start-up task runs
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_restored()

    def test_stale_check_leaves_a_live_session_alone(self):
        self.assertEqual(self.up().returncode, 0)
        changes = self.world()["mutations"]
        self.assertEqual(self.down(IfStale=True).returncode, 0)
        self.assertEqual(self.world()["mutations"], changes)
        self.assertTrue(self.state_file.exists())

    def test_crash_watcher_restores_when_the_app_dies(self):
        self.assertEqual(self.up().returncode, 0)
        session = json.loads(self.state_file.read_text(encoding="utf-8-sig"))["session"]
        command, env = self.command("route_watch.ps1", {"OwnerPid": OWNER, "Session": session})
        watcher = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(watcher.kill)
        time.sleep(3)
        self.assertIsNone(watcher.poll(), "watcher must wait while the app is alive")
        self.assertTrue(self.state_file.exists())
        self.change(alive={})
        self.assertEqual(watcher.wait(60), 0)
        self.assert_restored()

    def test_watcher_of_an_old_session_does_not_touch_a_new_one(self):
        self.assertEqual(self.up().returncode, 0)
        self.assertEqual(self.down(Session="0" * 32).returncode, 0)
        self.assertTrue(self.state_file.exists())

    def test_failed_restore_is_reported_and_retried(self):
        self.assertEqual(self.up().returncode, 0)
        self.change(failOn="Remove-NetFirewallRule")
        result = self.down()
        self.assertEqual(result.returncode, 1)
        self.assertIn("IPv6 block", result.stdout)
        self.assertTrue(self.state_file.exists())
        self.assertTrue(self.world()["tasks"], "recovery task must stay armed")
        self.change(failOn="")
        self.assertEqual(self.down().returncode, 0)
        self.assert_restored()

    def test_unrestored_session_blocks_a_new_connection(self):
        self.assertEqual(self.up().returncode, 0)
        changes = self.world()["mutations"]
        result = self.up()
        self.assertEqual(result.returncode, 1)
        self.assertIn("nothing was changed", result.stdout)
        self.assertEqual(self.world()["mutations"], changes)

    def test_damaged_state_file(self):
        self.assertEqual(self.up(server="100.72.250.52").returncode, 0)
        self.state_file.write_text("{half", encoding="utf-8")
        self.assertEqual(self.down().returncode, 0)
        world = self.world()
        self.assertEqual(world["nrpt"], self.before["nrpt"])
        self.assertEqual(world["firewall"], self.before["firewall"])
        self.assertEqual(world["routes"], self.before["routes"])
        self.assertFalse(self.state_file.exists())

    def test_real_cmdlets_accept_the_parameters(self):
        result = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                 str(TESTS / "check_cmdlets.ps1")], capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TunnelProcessTests(unittest.TestCase):
    """FullTunnel.stop(): a failed restore is retried once, after tun2socks has ended."""

    def run_stop(self, outcomes):
        full = routing.FullTunnel(Path("."))
        process = full.process = mock.Mock()
        ran = []

        def fake_powershell(script, *args):
            ran.append((script, process.terminate.called))
            if outcomes.pop(0):
                raise routing.RoutingError("cannot restore")
            return ""

        with mock.patch.object(routing, "powershell", fake_powershell), \
                mock.patch.object(routing, "is_admin", lambda: True):
            return full.stop(), ran

    def test_retry_succeeds(self):
        problem, ran = self.run_stop([True, False])
        self.assertIsNone(problem)
        self.assertEqual(ran, [("route_down.ps1", False), ("route_down.ps1", True)])

    def test_persistent_failure_is_reported(self):
        problem, _ = self.run_stop([True, True])
        self.assertIn("RESTORE_NETWORK.bat", problem)


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class RealBinaryTests(unittest.TestCase):
    def test_tun2socks_accepts_our_command_line(self):
        exe = ROOT / "Network" / "vendor" / "tun2socks.exe"
        command = routing.tun2socks_command(exe, 1080)
        self.assertEqual([a for a in command if a.startswith("-") and not a.startswith("--")], [])
        # --version makes it parse every flag and exit without creating an adapter.
        result = subprocess.run(command + ["--version"], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class InstallerTests(unittest.TestCase):
    """The real install and uninstall scripts, redirected into a temporary folder."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.box = Path(folder.name) / "with space"
        package = self.box / "pkg"
        for name in ("Installer", "Network"):
            shutil.copytree(ROOT / name, package / name, ignore=shutil.ignore_patterns("vendor"))
        for role in ("Office", "Village"):
            app = package / "Release" / f"OfficeLink{role}"
            app.mkdir(parents=True)
            (app / f"OfficeLink{role}.exe").write_bytes(b"stand-in")

    def run_script(self, script, *args):
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
             str(TESTS / "installer_sandbox.ps1"), "-Box", str(self.box), "-Script", script, *args],
            capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def names(self, folder):
        return sorted(f.name for f in (self.box / folder).glob("*")) if (self.box / folder).exists() else []

    def test_village_install_and_uninstall(self):
        out = self.run_script("install.ps1", "-Role", "Village")
        self.assertNotIn("INSTALL FAILED", out)
        program = self.box / "ProgramFiles" / "OfficeLink OLT"
        for relative in ("Village/OfficeLinkVillage.exe", "route_down.ps1", "netlib.ps1", "uninstall.ps1",
                         "Restore Network.bat"):
            self.assertTrue((program / relative).exists(), relative)
        self.assertIn('\\"%~dp0route_down.ps1\\"', (program / "Restore Network.bat").read_text())
        self.assertEqual(self.names("CommonDesktopDirectory"),
                         ["OfficeLink Restore Network.lnk", "OfficeLink Village.lnk"])
        self.assertEqual(self.names("firewall"), [])  # the village needs no inbound rule
        self.run_script("uninstall.ps1")
        self.assertFalse(program.exists())
        self.assertEqual(self.names("CommonDesktopDirectory"), [])

    def test_office_install_opens_only_the_tailscale_range(self):
        out = self.run_script("install.ps1", "-Role", "Office")
        self.assertNotIn("INSTALL FAILED", out)
        rule = (self.box / "firewall" / "rule.txt").read_text(encoding="utf-8-sig")
        self.assertIn("Inbound Allow TCP 8765 100.64.0.0/10", rule)
        self.assertEqual(self.names("CommonStartup"), ["OfficeLink Office.lnk"])
        self.run_script("uninstall.ps1")
        self.assertEqual(self.names("CommonStartup"), [])
        self.assertEqual(self.names("firewall"), [])


class FakeFullTunnel:
    def __init__(self):
        self.calls, self.process, self.alive = [], None, True
        self.start_error = self.stop_problem = None

    def preflight(self):
        pass

    def start(self, server_ip, port):
        self.calls.append("start")
        if self.start_error:
            raise self.start_error
        self.process = object()

    def stop(self):
        self.calls.append("stop")
        self.process = None
        return self.stop_problem

    def recover(self):
        pass


class AppRecoveryTests(unittest.IsolatedAsyncioTestCase):
    """The village app must call the restore step on every way out of full mode."""

    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        patcher = mock.patch.dict(os.environ, {"OFFICELINK_HOME": folder.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        security.make_certificate(root / "g.crt", root / "g.key")
        key = security.new_device_key()
        self.gateway = Gateway({"dev": {"name": "t", "key": key}}, root / "g.crt", root / "g.key", "127.0.0.1", 0)
        await self.gateway.start()
        self.addAsyncCleanup(self.gateway.stop)
        self.village = village_app.Village()
        self.village.settings["socks_port"] = 0
        self.village.pair(security.encode_pairing(
            "127.0.0.1", self.gateway.port, security.fingerprint_of_pem(root / "g.crt"), "dev", key))
        self.full = self.village.full = FakeFullTunnel()
        self.addAsyncCleanup(self.village.disconnect)

        async def egress(tunnel):
            return "203.0.113.1"

        self.patch(Tunnel, "public_ip_through_tunnel", egress)
        self.seen = self.patch(village_app, "fetch_public_ip", mock.Mock(return_value="203.0.113.1"))

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)
        return value

    async def test_successful_connection_then_disconnect(self):
        await self.village.connect("full")
        self.assertTrue(self.village.routed)
        self.assertEqual(self.full.calls, ["start"])
        await self.village.disconnect()
        self.assertEqual(self.full.calls, ["start", "stop"])
        self.assertFalse(self.village.routed)

    async def test_failed_verification_restores(self):
        self.seen.return_value = "198.51.100.7"  # traffic did not leave from the office
        with self.assertRaisesRegex(TunnelError, "rolled back"):
            await self.village.connect("full")
        self.assertEqual(self.full.calls, ["start", "stop"])

    async def test_failed_routing_restores(self):
        self.full.start_error = routing.RoutingError("boom")
        with self.assertRaisesRegex(routing.RoutingError, "boom"):
            await self.village.connect("full")
        self.assertEqual(self.full.calls, ["start", "stop"])

    async def test_failed_connection_never_touches_routing(self):
        await self.gateway.stop()
        with self.assertRaises(TunnelError):
            await self.village.connect("full")
        self.assertEqual(self.full.calls, [])

    async def test_failed_restore_is_shown(self):
        await self.village.connect("full")
        self.full.stop_problem = "Network restore failed."
        await self.village.disconnect()
        self.assertEqual(self.village.note, "Network restore failed.")

    async def test_virtual_adapter_dying_restores(self):
        await self.village.connect("full")
        self.full.alive = False
        await village_app.asyncio.wait_for(self.village._watch, 10)
        self.assertEqual(self.full.calls, ["start", "stop"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
