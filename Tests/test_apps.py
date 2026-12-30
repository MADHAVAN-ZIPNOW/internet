"""Application selection, per-application tracking, logs, DNS option and both windows."""
import asyncio
import os
import sys
import tempfile
import tkinter
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for folder in ("Core", "Village_PC", "Office_PC", "Tests"):
    sys.path.insert(0, str(ROOT / folder))

import test_officelink as base  # noqa: E402
import test_recovery as recovery  # noqa: E402
from officelink import apps, common, logs, routing, security  # noqa: E402

WINDOWS = sys.platform == "win32"
SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"


def fake_program(folder: Path, relative: str) -> str:
    path = folder / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ")
    return str(path)


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

    def test_how_programs_are_classified(self):
        for name, kind in (("a/chrome.exe", "chromium"), ("b/msedge.exe", "chromium"), ("c/firefox.exe", "firefox"),
                           ("d/curl.exe", "terminal"), ("e/Telegram.exe", "manual"), ("f/notepad.exe", "unsupported"),
                           ("WindowsApps/x/chrome.exe", "unsupported")):
            self.assertEqual(apps.classify(fake_program(self.folder, name)), kind, name)
        electron = fake_program(self.folder, "g/Chat.exe")
        fake_program(self.folder, "g/resources/app.asar")
        self.assertEqual(apps.classify(electron), "electron")
        self.assertEqual(apps.classify(str(self.folder / "gone.exe")), "missing")

    def test_invalid_paths_are_refused(self):
        fake_program(self.folder, "notes.txt")
        for bad in ("", "app.exe", str(self.folder / "missing.exe"), str(self.folder / "notes.txt"),
                    str(self.folder)):
            with self.assertRaises(ValueError):
                apps.validate_exe(bad)
        good = fake_program(self.folder, "My Tools/tool.exe")
        self.assertEqual(apps.validate_exe(f'  "{good}" '), os.path.normpath(good))

    def test_selection_is_saved_restored_and_removed(self):
        store = self.folder / "apps.json"
        chrome = fake_program(self.folder, "a/chrome.exe")
        edge = fake_program(self.folder, "b/msedge.exe")
        other = fake_program(self.folder, "c/game.exe")
        selection = apps.Selection(store)
        selection.add_custom(chrome)
        selection.set(edge, True)
        selection.set(edge.upper(), True)  # the same file must not appear twice
        selection.add_custom(other)  # listed, but it cannot be routed so it is not ticked
        again = apps.Selection(store)
        self.assertEqual(len(again.selected), 2)
        self.assertTrue(again.is_selected(chrome))
        self.assertFalse(again.is_selected(other))
        self.assertEqual({a["exe"].lower() for a in again.merge([])}, {"chrome.exe", "msedge.exe", "game.exe"})
        os.remove(chrome)
        self.assertEqual([a["kind"] for a in again.merge([]) if a["exe"] == "chrome.exe"], ["missing"])
        again.remove(chrome)
        self.assertFalse(apps.Selection(store).is_selected(chrome))

    def test_launch_commands_point_at_the_tunnel(self):
        profiles = self.folder / "profiles"
        args, _ = apps.launch_plan(fake_program(self.folder, "a/chrome.exe"), 1234, profiles)
        self.assertIn("--proxy-server=socks5://127.0.0.1:1234", args)
        self.assertIn(f"--user-data-dir={profiles / 'chrome'}", args)
        args, _ = apps.launch_plan(fake_program(self.folder, "b/firefox.exe"), 1234, profiles)
        prefs = (profiles / "firefox" / "user.js").read_text()
        self.assertIn('user_pref("network.proxy.socks_port", 1234);', prefs)
        self.assertIn('user_pref("network.proxy.socks_remote_dns", true);', prefs)
        _, env = apps.launch_plan(fake_program(self.folder, "c/git.exe"), 1234, profiles)
        self.assertEqual(env["ALL_PROXY"], "socks5h://127.0.0.1:1234")
        with self.assertRaises(ValueError):
            apps.launch(fake_program(self.folder, "d/game.exe"), 1234, profiles)

    def test_running_electron_app_is_not_silently_left_outside(self):
        program = fake_program(self.folder, "g/Chat.exe")
        fake_program(self.folder, "g/resources/app.asar")
        with mock.patch.object(apps, "running_paths", return_value=[program]):
            with self.assertRaisesRegex(ValueError, "already running"):
                apps.launch(program, 1234, self.folder)

    @unittest.skipUnless(WINDOWS, "Windows only")
    def test_discovery_finds_real_programs(self):
        found = apps.discover()
        names = {a["exe"].lower() for a in found}
        self.assertIn("cmd.exe", names)
        self.assertIn("curl.exe", names)
        self.assertEqual(len(found), len({apps.key_of(a["path"]) for a in found}), "duplicates")
        self.assertIn(apps.key_of(sys.executable), map(apps.key_of, apps.running_paths()))
        self.assertIsNotNone(apps.icon_image(str(SYSTEM32 / "cmd.exe")))


class LogTests(unittest.TestCase):
    def test_secrets_never_reach_the_log_page_or_export(self):
        key = security.new_device_key()
        code = security.encode_pairing("100.64.0.1", 8765, "ab" * 32, "dev", key)
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "officelink.log").write_text(
                f"2026-12-30 10:00:00,000 INFO pairing {code}\n"
                f"2026-12-30 10:00:01,000 WARNING authentication failed key={key}\n"
                "2026-12-30 10:00:02,000 INFO routing script route_down.ps1: restored\n", encoding="utf-8")
            entries = logs.read(folder)
            logs.export(entries, folder / "out.txt")
            text = (folder / "out.txt").read_text(encoding="utf-8")
        self.assertNotIn(key, text)
        self.assertNotIn(code, text)
        self.assertEqual([e[2] for e in entries], ["Recovery", "Authentication", "Authentication"])
        self.assertEqual(len(logs.search(entries, "failed", "Authentication")), 1)


@unittest.skipUnless(WINDOWS, "Windows only")
class DnsOptionTests(recovery.ScriptRecoveryTests):
    def test_chosen_dns_servers_are_applied_and_rolled_back(self):
        result = self.run_script("route_up.ps1", ServerIp="203.0.113.9", OwnerPid=recovery.OWNER,
                                 Dns="9.9.9.9,149.112.112.112")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.world()["adapters"]["OfficeLink"]["dns4"], ["9.9.9.9", "149.112.112.112"])
        self.assertEqual(self.down().returncode, 0)
        self.assert_restored()


for name in [n for n in vars(recovery.ScriptRecoveryTests) if n.startswith("test_")]:
    setattr(DnsOptionTests, name, None)  # already run by test_recovery
del name


class SessionTests(base.TunnelTests):
    """Reuses the real TLS gateway fixture."""

    @unittest.skipUnless(WINDOWS, "Windows only")
    async def test_traffic_is_attributed_to_the_program_that_sent_it(self):
        tunnel = base.Tunnel(self.pairing())
        await tunnel.start()
        socks = base.SocksServer(tunnel, 0, identify=apps.owner_of_connection)
        await socks.start()
        self.cleanup += [tunnel, socks]
        _, writer, code, _ = await self.socks(socks.port, target=self.echo_port)
        self.assertEqual(code, 0)
        self.assertEqual([apps.key_of(p) for p in socks.clients], [apps.key_of(apps.process_path(os.getpid()))])
        self.assertEqual(tunnel.device_name, "test")
        self.assertGreater(tunnel.last_ok, 0)
        writer.close()

    async def test_reconnect_can_be_switched_off(self):
        import village_app
        with mock.patch.dict(os.environ, {"OFFICELINK_HOME": self.folder.name}):
            village = village_app.Village()
        village.save_settings = lambda: None
        village.pairing = lambda: self.pairing()
        village.settings.update(auto_reconnect=False, socks_port=0)

        async def egress(_tunnel):
            return "203.0.113.5"

        with mock.patch.object(base.Tunnel, "public_ip_through_tunnel", egress):
            await village.connect("apps")
        self.assertGreater(village.connected_since, 0)
        await self.gateway.stop()
        await base.until(lambda: village.tunnel is None and village.socks is None)
        await asyncio.sleep(0.2)
        self.assertIn("lost", village.note)


for name in [n for n in vars(base.TunnelTests) if n.startswith("test_")]:
    setattr(SessionTests, name, None)  # already run by test_officelink
del name


class PreflightTests(unittest.TestCase):
    def test_full_tunnel_is_refused_until_it_is_safe(self):
        tunnel = routing.FullTunnel(Path("."))
        with mock.patch.object(routing, "is_admin", return_value=False):
            with self.assertRaisesRegex(routing.RoutingError, "administrator"):
                tunnel.preflight()
        with mock.patch.object(routing, "is_admin", return_value=True), \
                mock.patch.object(routing, "tailscale_exit_node_active", return_value=True):
            with self.assertRaisesRegex(routing.RoutingError, "exit node|Missing"):
                tunnel.preflight()


@unittest.skipUnless(WINDOWS, "Windows only")
class WindowTests(unittest.TestCase):
    """Builds every screen of both programs for real and refreshes it."""

    def exercise(self, window):
        tkinter._default_root = window  # several windows in one process: icons belong to this one
        window.withdraw()
        errors = []
        window.report_callback_exception = lambda *args: errors.append(args)
        try:
            for key, page in window.pages.items():
                window.show(key)
                window.tick()
                page.tick()
                window.update()
        finally:
            window.destroy()
        self.assertEqual(errors, [])
        return list(window.pages)

    def test_every_page_of_both_programs(self):
        import office_app
        import office_ui
        import village_app
        import village_ui
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"OFFICELINK_HOME": temp}), \
                mock.patch.object(apps, "discover", return_value=[apps.make_entry(str(SYSTEM32 / "cmd.exe"))]):
            office = office_app.Office()
            office.add_device("Laptop")
            self.assertEqual(len(self.exercise(office_ui.OfficeWindow(office, lambda on: None))), 9)
            village = village_app.Village()
            self.assertEqual(len(self.exercise(village_ui.VillageWindow(village, lambda: False))), 8)

    def test_controls_do_what_they_say(self):
        import time
        import office_app
        import office_ui
        import village_app
        import village_ui
        from officelink import ui

        def pump(window, until, timeout=40):
            end = time.time() + timeout
            while not until():
                self.assertLess(time.time(), end, "timed out")
                window.update()
                time.sleep(0.02)

        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"OFFICELINK_HOME": temp}):
            chrome = fake_program(Path(temp), "p/chrome.exe")
            office = office_app.Office()
            office.settings.update(pair_host="127.0.0.1", port=0, bind="127.0.0.1")
            gateway_window = office_ui.OfficeWindow(office, lambda on: None)
            gateway_window.withdraw()
            said = []
            gateway_window.info = gateway_window.error = said.append
            gateway_window.ask = lambda text: True
            gateway_window.start_gateway()
            office.settings["port"] = office.gateway.port
            pairing = gateway_window.pages["pairing"]
            pairing.name.insert(0, "Laptop")
            pairing.create()
            code = pairing.value
            self.assertTrue(code.startswith("OLT1-"))
            pairing.copy()
            self.assertEqual(gateway_window.clipboard_get(), code)
            target = str(Path(temp) / "code.olt")
            with mock.patch("tkinter.filedialog.asksaveasfilename", return_value=target):
                pairing.save()
            pairing.hide()
            self.assertEqual(pairing.value, "")

            config = gateway_window.pages["config"]
            config.fields["port"].delete(0, "end")
            config.fields["port"].insert(0, "99999")
            config.apply()
            self.assertIn("port", said[-1])

            with mock.patch.object(apps, "discover", return_value=[apps.make_entry(chrome, "Chrome")]):
                village = village_app.Village()
                village.settings["socks_port"] = 0
                window = village_ui.VillageWindow(village, lambda: False)
                tkinter._default_root = window
                window.withdraw()
                window.info = window.error = said.append
                window.ask = lambda text: True
                picker = window.pages["apps"]
                window.show("apps")
                pump(window, lambda: picker.found)
                picker.select_all(True)
                self.assertEqual(village.selection.selected, [os.path.normpath(chrome)])
                picker.select_all(False)
                self.assertEqual(village.selection.selected, [])
                picker.rows[0]["variable"].set(True)
                picker.toggle(0)
                self.assertEqual(len(village.selection.selected), 1)
                picker.remove(0)
                self.assertEqual(village.selection.selected, [])
                picker.add(str(Path(temp) / "nothing.exe"))
                self.assertIn("No program", said[-1])
                picker.add(chrome)
                picker.query.delete(0, "end")
                picker.query.insert(0, "zzz")
                picker.filter(reset=True)
                self.assertEqual(picker.shown_apps, [])

                page = window.pages["pairing"]
                page.save("rubbish")
                self.assertIn("OLT1-", said[-1])
                with mock.patch("tkinter.filedialog.askopenfilename", return_value=target):
                    page.import_file()
                self.assertIsNotNone(village.pairing())
                page.test()
                pump(window, lambda: page.auth != "Not tested")
                self.assertEqual(page.auth, "Accepted")
                self.assertEqual(village.settings["device_name"], "Laptop")

                async def egress(_tunnel):
                    return "203.0.113.5"

                with mock.patch.object(base.Tunnel, "public_ip_through_tunnel", egress), \
                        mock.patch.object(apps, "launch", return_value="Started chrome.exe") as launch:
                    picker.launch()  # not connected: offers to connect, then launches
                    pump(window, lambda: launch.called and any("Started" in s for s in said))
                    self.assertTrue(village.tunnel)
                    window.reconnect()
                    pump(window, lambda: not window.busy and village.tunnel)
                    window.disconnect()
                    pump(window, lambda: not window.busy)
                self.assertIsNone(village.tunnel)

                window.pages["mode"].choose("full")
                self.assertEqual(village.settings["mode"], "full")
                window.pages["mode"].choose("apps")
                settings = window.pages["settings"]
                settings.set_theme("light")
                settings.set_theme("dark")
                settings.put("timeout", 30)
                self.assertEqual(village_app.Village().settings["timeout"], 30)
                with mock.patch.object(village_ui, "set_startup") as startup:
                    settings.set_startup(True)
                    startup.assert_called_once_with(True)
                viewer = window.pages["logs"]
                (village.dir / "officelink.log").write_text("2026-12-30 10:00:00,000 INFO hello\n", "utf-8")
                viewer.shown()
                viewer.detail(0)
                out = str(Path(temp) / "log.txt")
                with mock.patch("tkinter.filedialog.asksaveasfilename", return_value=out):
                    viewer.export()
                self.assertIn("hello", Path(out).read_text("utf-8"))
                page.forget()
                self.assertIsNone(village.pairing())
                window.close()

            devices = gateway_window.pages["devices"]
            device = next(iter(office.devices))
            devices.tick()
            devices.table.selected = device
            devices.remove()
            self.assertEqual(office.devices, {})
            gateway_window.set_sharing(False)
            self.assertFalse(office.settings["sharing"])
            gateway_window.stop_gateway()
            self.assertIsNone(office.gateway)
            gateway_window.destroy()
        self.assertTrue(ui.build_info())

    def test_removed_device_is_forgotten(self):
        import office_app
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"OFFICELINK_HOME": temp}):
            office = office_app.Office()
            device = office.add_device("Laptop")
            office.remove_device(device)
            self.assertNotIn(device, office_app.Office().devices)


if __name__ == "__main__":
    unittest.main(verbosity=2)
