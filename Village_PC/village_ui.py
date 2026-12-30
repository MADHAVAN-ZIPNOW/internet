"""The village application's screens."""
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk

from officelink import apps, common, diagnostics, routing, ui
from officelink.client import Tunnel, TunnelError
from officelink.common import human_bytes, log
from officelink.gateway import fetch_public_ip

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "OfficeLinkVillage"
MODE_NAMES = {"apps": "Selected Applications", "full": "Full Tunnel"}


def startup_enabled() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_NAME)
        return True
    except OSError:
        return False


def set_startup(enabled: bool):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            if getattr(sys, "frozen", False):
                command = f'"{sys.executable}"'
            else:
                script = Path(__file__).with_name("village_app.py")
                command = f'"{sys.executable.replace("python.exe", "pythonw.exe")}" "{script}"'
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass


def duration(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:d}:{minutes:02d}:{seconds:02d}"


class DashboardPage(ui.Page):
    title, icon = "Dashboard", "\uE80F"
    subtitle = "Connection to the office at a glance. All figures are measured by this program."

    def build(self):
        app = self.shell
        head = ui.card(self.body)
        head.pack(fill="x", padx=5, pady=(0, 6))
        self.dot = ui.Dot(head)
        self.dot.widget.pack(side="left", padx=(18, 12))
        text = ctk.CTkFrame(head, fg_color="transparent")
        text.pack(side="left", fill="x", expand=True, pady=12)
        self.status = ui.label(text, "Disconnected", 22, True)
        self.status.pack(fill="x")
        self.note = ui.label(text, "", 12, color=ui.MUTED, wraplength=470, justify="left")
        self.note.pack(fill="x")
        self.disconnect = ui.button(head, "Disconnect", app.disconnect, "secondary", 130)
        self.disconnect.pack(side="right", padx=(6, 16))
        self.connect = ui.button(head, "Connect", app.connect, width=130)
        self.connect.pack(side="right")
        self.warning = ui.label(self.body, "", 12, True, ui.WARN, wraplength=840, justify="left")
        self.warning.pack(fill="x", padx=10)
        self.tiles = ui.tiles(self.body, (
            "Office computer", "Office Tailscale IP", "Tunnel", "Routing mode",
            "Office public IP", "This PC's public IP", "Connected for", "Latency",
            "Download speed", "Upload speed", "Data transferred", "Reconnections"))
        self.previous = (time.monotonic(), 0, 0)

    def tick(self):
        app, village = self.shell, self.shell.village
        tunnel = village.tunnel
        state = tunnel.state if tunnel else "disconnected"
        if app.busy:
            title, colour, pulse = "Working...", ui.ACCENT[1], True
        elif state == "connected" and not tunnel.sharing:
            title, colour, pulse = "Connected, office sharing is OFF", ui.WARN, False
        else:
            title, colour, pulse = {"connected": ("Connected", ui.GOOD, False),
                                    "reconnecting": ("Reconnecting...", ui.WARN, True),
                                    "disconnected": ("Disconnected", ui.IDLE, False)}[state]
        self.status.configure(text=title)
        self.dot.set(colour, pulse)
        note = village.note or ("Press Connect to start." if village.pairing() else "Pair this PC first (Pairing page).")
        if state == "reconnecting":
            note = tunnel.message or ("Waiting for the office. " + (
                "Internet is paused until it returns; Disconnect restores your normal connection."
                if village.routed else ""))
        self.note.configure(text=note)
        self.connect.configure(state="disabled" if app.busy or tunnel else "normal")
        self.disconnect.configure(state="normal" if app.busy or tunnel else "disabled")
        self.warning.configure(text="Tailscale exit node is ON. All traffic already goes through the office "
                                    "without OfficeLink. Set Exit node to None in the Tailscale menu."
                               if app.tailscale.get("exit_node") else "")

        pairing = village.pairing() or {}
        host = pairing.get("host", "")
        self.tiles["Office computer"].set(app.tailscale.get("names", {}).get(host) or ("-" if not host else "Unknown"))
        self.tiles["Office Tailscale IP"].set(host or "-")
        self.tiles["Tunnel"].set({"connected": "Up", "reconnecting": "Lost", "disconnected": "Down"}[state], colour
                                 if state != "disconnected" else ui.TEXT)
        self.tiles["Routing mode"].set(MODE_NAMES[village.settings["mode"]])
        self.tiles["Office public IP"].set((tunnel.office_public_ip if tunnel else "") or "-")
        self.tiles["This PC's public IP"].set(app.direct_ip or "-")
        self.tiles["Connected for"].set(duration(time.time() - village.connected_since)
                                        if village.connected_since else "-")
        latency = tunnel.latency_ms if tunnel else None
        self.tiles["Latency"].set(f"{latency} ms" if latency is not None else "-")
        now = time.monotonic()
        up, down = (tunnel.up, tunnel.down) if tunnel else (0, 0)
        then, last_up, last_down = self.previous
        elapsed = max(now - then, 0.001)
        if elapsed >= 0.5:
            self.tiles["Upload speed"].set(f"{human_bytes(max(up - last_up, 0) / elapsed)}/s")
            self.tiles["Download speed"].set(f"{human_bytes(max(down - last_down, 0) / elapsed)}/s")
            self.previous = (now, up, down)
        self.tiles["Data transferred"].set(human_bytes(up + down))
        if tunnel:
            heard = f"heard {int(time.time() - tunnel.last_ok)} s ago" if tunnel.last_ok else ""
            self.tiles["Reconnections"].set(f"{tunnel.reconnects} of {tunnel.attempts} tries"
                                            if tunnel.attempts else f"0  ·  {heard}")
        else:
            self.tiles["Reconnections"].set("-")


class ModePage(ui.Page):
    title, icon = "Connection Mode", "\uE8AB"
    subtitle = "Choose what uses the office internet. The choice applies at the next Connect."

    def build(self):
        grid = ctk.CTkFrame(self.body, fg_color="transparent")
        grid.pack(fill="x")
        texts = {
            "apps": ("A.  Selected Applications",
                     "Only programs you launch from the Applications page use the office.\n\n"
                     "Everything else keeps this PC's normal internet.\n\n"
                     "No administrator rights. Nothing in Windows is changed.\n\n"
                     "Works with Chrome, Edge, other Chromium browsers, Firefox, Electron apps and "
                     "curl/git. Other programs cannot be routed this way."),
            "full": ("B.  Full Tunnel",
                     "All supported IPv4 internet traffic of this PC goes through the office.\n\n"
                     "Needs administrator rights. Windows routes, DNS and a firewall rule change and "
                     "are restored on Disconnect, crash or restart.\n\n"
                     "Public IPv6 is blocked and ping is not carried."),
        }
        self.cards, self.buttons = {}, {}
        for column, (mode, (title, body)) in enumerate(texts.items()):
            box = ui.card(grid, border_width=2, border_color=ui.LINE)
            box.grid(row=0, column=column, sticky="nsew", padx=5)
            grid.columnconfigure(column, weight=1, uniform="modes")
            ui.label(box, title, 17, True).pack(fill="x", padx=18, pady=(14, 6))
            ui.label(box, body, 12, color=ui.MUTED, wraplength=370, justify="left", anchor="nw",
                     height=210).pack(fill="x", padx=18)
            self.buttons[mode] = ui.button(box, "Use this mode", lambda m=mode: self.choose(m), width=160)
            self.buttons[mode].pack(anchor="w", padx=18, pady=(8, 16))
            self.cards[mode] = box
        box = ui.card(self.body)
        box.pack(fill="x", padx=5, pady=10)
        ui.label(box, "Full Tunnel safety checks", 14, True).pack(fill="x", padx=18, pady=(10, 2))
        self.checks = ui.label(box, "", 12, color=ui.MUTED, justify="left")
        self.checks.pack(fill="x", padx=18, pady=(0, 10))

    def choose(self, mode):
        village = self.shell.village
        if village.tunnel or self.shell.busy:
            self.shell.info("Disconnect first, then change the mode.")
            return
        if mode == "full" and not self.shell.ask(
                "Full Tunnel changes this PC's routes, DNS and firewall while connected.\n\n"
                "If anything goes wrong, use 'OfficeLink Restore Network' on the desktop, or restart the PC.\n\n"
                "The office connection is verified before anything changes. Use Full Tunnel?"):
            return
        village.settings["mode"] = mode
        village.save_settings()
        self.tick()

    def tick(self):
        village = self.shell.village
        chosen = village.settings["mode"]
        for mode, box in self.cards.items():
            box.configure(border_color=ui.ACCENT if mode == chosen else ui.LINE)
            self.buttons[mode].configure(text="Selected" if mode == chosen else "Use this mode",
                                         state="disabled" if mode == chosen else "normal")
        vendor = routing.resource_dir() / "vendor"
        items = (("Paired with the office", bool(village.pairing())),
                 ("Running as administrator (OfficeLink restarts itself when needed)", routing.is_admin()),
                 ("Tailscale exit node is off", not self.shell.tailscale.get("exit_node")),
                 ("Wintun and tun2socks files present",
                  (vendor / "wintun.dll").exists() and (vendor / "tun2socks.exe").exists()),
                 ("Office tunnel verified before any change (done during Connect)", None))
        marks = {True: "✔", False: "✖", None: "•"}
        self.checks.configure(text="\n".join(f"{marks[ok]}  {text}" for text, ok in items))


class AppsPage(ui.Page):
    title, icon = "Applications", "\uE71D"
    subtitle = "Tick the programs that should use the office, then press Launch selected."
    PER_PAGE = 7
    WIDTHS = (300, 130, 64, 104)

    def build(self):
        self.found, self.shown_apps, self.page, self.loading, self.icons = [], [], 0, False, {}
        bar = ui.row(self.body, padx=5)
        self.query = ui.entry(bar, "Search applications", 230)
        self.query.pack(side="left")
        self.query.bind("<KeyRelease>", lambda _e: self.filter(reset=True))
        self.view = ctk.CTkSegmentedButton(bar, values=["Supported", "Selected", "All"], font=ui.font(),
                                           command=lambda _v: self.filter(reset=True), height=34,
                                           selected_color=ui.ACCENT, selected_hover_color=ui.ACCENT_HOVER)
        self.view.set("Supported")
        self.view.pack(side="left", padx=8)
        ui.button(bar, "Refresh", self.load, "secondary", 84).pack(side="left")
        ui.button(bar, "Select all", lambda: self.select_all(True), "secondary", 88).pack(side="left", padx=8)
        ui.button(bar, "Clear all", lambda: self.select_all(False), "secondary", 84).pack(side="left")

        bar = ui.row(self.body, padx=5, pady=6)
        self.path = ui.entry(bar, r"Custom program path, for example C:\Tools\app.exe", 520)
        self.path.pack(side="left")
        self.path.bind("<Return>", lambda _e: self.add(self.path.get()))
        ui.button(bar, "Add path", lambda: self.add(self.path.get()), "secondary", 90).pack(side="left", padx=8)
        ui.button(bar, "Browse for .exe", self.browse, "secondary", 130).pack(side="left")

        table = ui.card(self.body)
        table.pack(fill="x", padx=5)
        head = ui.row(table, padx=10, pady=(6, 0))
        ui.label(head, "SELECT", 11, True, ui.MUTED, width=76).pack(side="left")
        for text, width in zip(("Application", "Executable", "Support", "Status"), self.WIDTHS):
            ui.label(head, text.upper(), 11, True, ui.MUTED, width=width).pack(side="left", padx=4)
        self.rows = [self._make_row(table, index) for index in range(self.PER_PAGE)]
        ctk.CTkFrame(table, fg_color="transparent", height=4).pack()

        foot = ui.row(self.body, padx=5, pady=(6, 0))
        self.launch_button = ui.button(foot, "Launch selected", self.launch, width=150)
        self.launch_button.pack(side="left")
        self.count = ui.label(foot, "", 13, True)
        self.count.pack(side="left", padx=12)
        self.next = ui.button(foot, "Next", lambda: self.turn(1), "secondary", 84)
        self.next.pack(side="right")
        self.page_label = ui.label(foot, "", 12, color=ui.MUTED)
        self.page_label.pack(side="right", padx=10)
        self.prev = ui.button(foot, "Previous", lambda: self.turn(-1), "secondary", 84)
        self.prev.pack(side="right")
        self.help = ui.label(self.body, "Click a program to see how it is routed.", 12, color=ui.MUTED,
                             wraplength=840, justify="left")
        self.help.pack(fill="x", padx=8, pady=4)

    def _make_row(self, master, index):
        line = ctk.CTkFrame(master, fg_color="transparent", corner_radius=8)
        line.pack(fill="x", padx=10, pady=1)
        variable = tk.BooleanVar()
        check = ctk.CTkCheckBox(line, text="", width=28, variable=variable, fg_color=ui.ACCENT,
                                checkbox_width=20, checkbox_height=20, command=lambda: self.toggle(index))
        check.pack(side="left", padx=(8, 4))
        picture = ctk.CTkLabel(line, text="", width=32, height=36)
        picture.pack(side="left")
        names = ctk.CTkFrame(line, fg_color="transparent", width=self.WIDTHS[0], height=38)
        names.pack(side="left", padx=4)
        names.pack_propagate(False)
        name = ui.label(names, "", 13, True, height=19)
        name.pack(fill="x")
        path = ui.label(names, "", 10, color=ui.MUTED, height=16)
        path.pack(fill="x")
        exe = ui.label(line, "", 12, width=self.WIDTHS[1])
        exe.pack(side="left", padx=4)
        support = ui.label(line, "", 12, True, width=self.WIDTHS[2])
        support.pack(side="left", padx=4)
        status = ui.label(line, "", 12, width=self.WIDTHS[3])
        status.pack(side="left", padx=4)
        remove = ui.button(line, "Remove", lambda: self.remove(index), "secondary", 70)
        for widget in (picture, names, name, path, exe, support, status):
            widget.bind("<Button-1>", lambda _e: self.explain(index))
        return dict(line=line, variable=variable, check=check, picture=picture, name=name, path=path, exe=exe,
                    support=support, status=status, remove=remove)

    def shown(self):
        if not self.found and not self.loading:
            self.load()

    def load(self):
        if self.loading:
            return
        self.loading = True
        self.help.configure(text="Looking for installed and running programs...")

        def done(result, error):
            self.loading = False
            self.found = result or []
            self.icons = {}
            self.help.configure(text=f"Search failed: {error}" if error else
                                f"Found {len(self.found)} programs. Click one to see how it is routed.")
            self.filter(reset=True)

        self.shell.background(apps.discover, done)

    def listing(self):
        return self.shell.village.selection.merge(self.found)

    def filter(self, reset=False):
        selection, needle = self.shell.village.selection, self.query.get().strip().lower()
        view = self.view.get()
        custom = {apps.key_of(p) for p in selection.custom}
        result = []
        for app in self.listing():
            if needle and needle not in f"{app['name']} {app['exe']} {app['path']}".lower():
                continue
            if view == "Selected" and not selection.is_selected(app["path"]):
                continue
            if view == "Supported" and not (apps.SUPPORT[app["kind"]][1] or apps.key_of(app["path"]) in custom):
                continue
            result.append(app)
        self.shown_apps = result
        if reset:
            self.page = 0
        self.draw()

    def turn(self, step):
        self.page += step
        self.draw()

    def _icon(self, path):
        if path not in self.icons:
            try:
                image = apps.icon_image(path)
            except (OSError, ValueError):
                image = None
            self.icons[path] = ctk.CTkImage(image, size=(24, 24)) if image else None
        return self.icons[path]

    def draw(self):
        selection = self.shell.village.selection
        pages = max(1, (len(self.shown_apps) + self.PER_PAGE - 1) // self.PER_PAGE)
        self.page = min(max(self.page, 0), pages - 1)
        custom = {apps.key_of(p) for p in selection.custom}
        for index, widgets in enumerate(self.rows):
            position = self.page * self.PER_PAGE + index
            app = self.shown_apps[position] if position < len(self.shown_apps) else None
            if not app:
                widgets["check"].pack_forget()
                widgets["remove"].pack_forget()
                for name in ("name", "path", "exe", "support", "status"):
                    widgets[name].configure(text="")
                widgets["picture"].configure(image=None, text="")
                continue
            widgets["check"].pack(side="left", padx=(8, 4), before=widgets["picture"])
            label, allowed, _ = apps.SUPPORT[app["kind"]]
            chosen = selection.is_selected(app["path"])
            widgets["variable"].set(chosen)
            widgets["check"].configure(state="normal" if allowed or chosen else "disabled")
            icon = self._icon(app["path"])
            widgets["picture"].configure(image=icon, text="" if icon else "\uE74C",
                                         font=ctk.CTkFont(ui.ICONS, 18))
            path = app["path"] if len(app["path"]) < 52 else app["path"][:18] + "…" + app["path"][-32:]
            widgets["name"].configure(text=app["name"][:36])
            widgets["path"].configure(text=path)
            widgets["exe"].configure(text=app["exe"][:18])
            widgets["support"].configure(text=label, text_color={"Full": ui.GOOD, "Partial": ui.WARN,
                                                                 "Missing": ui.BAD, "No": ui.MUTED}.get(label, ui.TEXT))
            if apps.key_of(app["path"]) in custom or chosen:
                widgets["remove"].pack(side="right", padx=6)
            else:
                widgets["remove"].pack_forget()
        self.page_label.configure(text=f"Page {self.page + 1} of {pages}")
        self.prev.configure(state="normal" if self.page else "disabled")
        self.next.configure(state="normal" if self.page < pages - 1 else "disabled")
        self.count.configure(text=f"{len(selection.selected)} selected")
        self.tick()

    def _app(self, index):
        position = self.page * self.PER_PAGE + index
        return self.shown_apps[position] if position < len(self.shown_apps) else None

    def explain(self, index):
        app = self._app(index)
        if app:
            self.help.configure(text=f"{app['name']}: {apps.SUPPORT[app['kind']][2]}")

    def toggle(self, index):
        app = self._app(index)
        if app:
            self.shell.village.selection.set(app["path"], self.rows[index]["variable"].get())
            self.explain(index)
            self.filter()

    def remove(self, index):
        app = self._app(index)
        if app:
            self.shell.village.selection.remove(app["path"])
            self.filter()

    def select_all(self, on):
        selection = self.shell.village.selection
        if not on:
            selection.selected = []
        else:
            for app in self.shown_apps:
                if apps.SUPPORT[app["kind"]][1] and not selection.is_selected(app["path"]):
                    selection.selected.append(app["path"])
        selection.save()
        self.filter()

    def add(self, path):
        try:
            added = self.shell.village.selection.add_custom(path)
        except ValueError as exc:
            self.shell.error(str(exc))
            return
        self.path.delete(0, "end")
        self.view.set("All")
        self.query.delete(0, "end")
        self.query.insert(0, Path(added).name)
        self.filter(reset=True)
        self.help.configure(text=f"Added {Path(added).name}. {apps.SUPPORT[apps.classify(added)][2]}")

    def browse(self):
        path = filedialog.askopenfilename(parent=self.shell, title="Choose a program",
                                          filetypes=[("Programs", "*.exe")])
        if path:
            self.add(path)

    def launch(self):
        village = self.shell.village
        if not village.selection.selected:
            self.shell.info("Tick at least one application first.")
        elif village.socks:
            self.shell.launch_selected()
        elif self.shell.ask("Connect to the office in Selected Applications mode and launch them?"):
            village.settings["mode"] = "apps"
            village.save_settings()
            self.shell.connect(launch=True)

    def tick(self):
        socks = self.shell.village.socks
        used = {apps.key_of(path): info for path, info in (socks.clients.items() if socks else ())}
        for index, widgets in enumerate(self.rows):
            app = self._app(index)
            if not app:
                continue
            info = used.get(apps.key_of(app["path"]))
            if info:
                widgets["status"].configure(text=f"Using office ({info['count']})", text_color=ui.GOOD)
            else:
                widgets["status"].configure(text="Running" if app["running"] else "", text_color=ui.MUTED)


class PairingPage(ui.Page):
    title, icon = "Pairing", "\uE72E"
    subtitle = "Link this PC to the office gateway. The pairing code is a secret; do not post it anywhere."

    def build(self):
        self.tiles = ui.tiles(self.body, ("Office server", "Port", "Device name", "Device ID",
                                          "Pairing status", "Authentication"), columns=3)
        box = ui.card(self.body)
        box.pack(fill="x", padx=5, pady=8)
        ui.label(box, "1. On the office PC open OfficeLink Office > Pairing and create a code.\n"
                      "2. Send it to yourself privately, paste it below (or import the saved file) and press Save.",
                 12, color=ui.MUTED, justify="left").pack(fill="x", padx=16, pady=(12, 6))
        bar = ui.row(box, padx=16, pady=(0, 12))
        self.code = ui.entry(bar, "", 460, show="•")
        self.code.pack(side="left")
        ui.button(bar, "Save", lambda: self.save(self.code.get()), width=90).pack(side="left", padx=8)
        ui.button(bar, "Import file", self.import_file, "secondary", 110).pack(side="left")
        bar = ui.row(self.body, padx=5)
        self.test_button = ui.button(bar, "Test Connection", self.test, width=150)
        self.test_button.pack(side="left")
        ui.button(bar, "Reconnect", self.shell.reconnect, "secondary").pack(side="left", padx=8)
        ui.button(bar, "Forget pairing", self.forget, "secondary", 140).pack(side="left")
        self.result = ui.label(self.body, "", 13, wraplength=840, justify="left")
        self.result.pack(fill="x", padx=8, pady=10)
        self.auth = "Not tested"

    def save(self, code):
        try:
            self.shell.village.pair(code)
        except ValueError as exc:
            self.shell.error(str(exc))
            return
        self.code.delete(0, "end")
        self.auth = "Not tested"
        self.result.configure(text="Pairing saved (encrypted for your Windows account). Press Test Connection.",
                              text_color=ui.TEXT)
        self.tick()

    def import_file(self):
        path = filedialog.askopenfilename(parent=self.shell, title="Pairing code file",
                                          filetypes=[("Pairing code", "*.txt *.olt"), ("All files", "*.*")])
        if path:
            try:
                self.save(Path(path).read_text(encoding="utf-8-sig")[:4096])
            except (OSError, UnicodeDecodeError) as exc:
                self.shell.error(f"Could not read the file: {exc}")

    def test(self):
        village = self.shell.village
        pairing = village.pairing()
        if not pairing:
            self.shell.info("Save a pairing code first.")
            return
        self.test_button.configure(state="disabled", text="Testing...")

        async def probe():
            tunnel = Tunnel(pairing, pool_size=0, timeout=village.settings["timeout"])
            try:
                await tunnel.start()
                return tunnel.device_name, tunnel.latency_ms
            finally:
                await tunnel.stop()

        def done(result, error):
            self.test_button.configure(state="normal", text="Test Connection")
            if error:
                self.auth = "Failed"
                self.result.configure(text=str(error), text_color=ui.BAD)
            else:
                name, latency = result
                if name:
                    village.settings["device_name"] = name
                    village.save_settings()
                self.auth = "Accepted"
                self.result.configure(text=f"The office accepted this device ({latency} ms).", text_color=ui.GOOD)
            self.tick()

        self.shell.background(probe(), done)

    def forget(self):
        if self.shell.village.tunnel:
            self.shell.info("Disconnect first.")
        elif self.shell.ask("Remove the saved pairing from this PC?"):
            self.shell.village.forget_pairing()
            self.auth = "Not tested"
            self.tick()

    def tick(self):
        village = self.shell.village
        pairing = village.pairing() or {}
        tunnel = village.tunnel
        if tunnel and tunnel.device_name and village.settings.get("device_name") != tunnel.device_name:
            village.settings["device_name"] = tunnel.device_name
            village.save_settings()
        self.tiles["Office server"].set(pairing.get("host", "-"))
        self.tiles["Port"].set(str(pairing.get("port", "-")))
        self.tiles["Device name"].set(village.settings.get("device_name") or "-")
        self.tiles["Device ID"].set(pairing.get("device", "-"))
        self.tiles["Pairing status"].set("Paired" if pairing else "Not paired", ui.GOOD if pairing else ui.WARN)
        auth = "Accepted" if tunnel and tunnel.state == "connected" else self.auth
        if tunnel and "rejected" in tunnel.message:
            auth = "Rejected"
        self.tiles["Authentication"].set(auth, {"Accepted": ui.GOOD, "Failed": ui.BAD,
                                                "Rejected": ui.BAD}.get(auth, ui.TEXT))


class VillageDiagnostics(ui.DiagnosticsPage):
    def checks(self):
        return diagnostics.village(self.shell.village)


class SettingsPage(ui.Page):
    title, icon = "Settings", "\uE713"
    subtitle = "Saved immediately. Connection settings apply at the next Connect."

    def build(self):
        village = self.shell.village
        grid = ctk.CTkFrame(self.body, fg_color="transparent")
        grid.pack(fill="x")
        for column in (0, 1):
            grid.columnconfigure(column, weight=1, uniform="settings")

        def box(column, title, row=0):
            frame = ui.card(grid)
            frame.grid(row=row, column=column, sticky="nsew", padx=5, pady=5)
            ui.label(frame, title, 14, True).pack(fill="x", padx=16, pady=(10, 4))
            return frame

        def toggle(frame, text, key, value=None, command=None):
            widget, variable = ui.switch(frame, text, village.settings[key] if value is None else value,
                                         command or (lambda v, k=key: self.put(k, v)))
            widget.pack(anchor="w", padx=16, pady=4)
            return variable

        def choose(frame, text, values, current, command):
            line = ui.row(frame, padx=16, pady=3)
            ui.label(line, text).pack(side="left")
            ui.option(line, values, current, command).pack(side="right")

        start = box(0, "Startup and connection")
        self.startup = toggle(start, "Start OfficeLink when I sign in to Windows", None, startup_enabled(),
                              self.set_startup)
        toggle(start, "Connect when OfficeLink opens", "connect_on_start")
        toggle(start, "Reconnect automatically", "auto_reconnect")
        choose(start, "Connection timeout (seconds)", ["10", "20", "30", "60"], str(village.settings["timeout"]),
               lambda v: self.put("timeout", int(v)))
        ctk.CTkFrame(start, fg_color="transparent", height=6).pack()

        app_box = box(1, "Applications and appearance")
        toggle(app_box, "Launch selected apps after connecting", "launch_on_connect")
        toggle(app_box, "Block QUIC (recommended)", "block_quic")
        choose(app_box, "Theme", ["dark", "light", "system"], village.settings["theme"], self.set_theme)
        choose(app_box, "Logging level", ["INFO", "DEBUG", "WARNING"], village.settings["log_level"],
               self.set_level)
        ctk.CTkFrame(app_box, fg_color="transparent", height=6).pack()

        dns = box(0, "DNS in Full Tunnel", 1)
        choose(dns, "Resolvers", ["1.1.1.1,8.8.8.8", "1.1.1.1,1.0.0.1", "8.8.8.8,8.8.4.4", "9.9.9.9,149.112.112.112"],
               village.settings["dns"], lambda v: self.put("dns", v))
        ui.label(dns, "Lookups go through the tunnel to these servers.", 11, color=ui.MUTED).pack(
            fill="x", padx=16, pady=(0, 10))

        recovery = box(1, "Network recovery", 1)
        self.pending = ui.label(recovery, "", 12, wraplength=370, justify="left")
        self.pending.pack(fill="x", padx=16)
        ui.button(recovery, "Restore network now", self.restore, "secondary", 180).pack(anchor="w", padx=16,
                                                                                     pady=(6, 12))

    def put(self, key, value):
        self.shell.village.settings[key] = value
        self.shell.village.save_settings()

    def set_startup(self, value):
        try:
            set_startup(value)
        except OSError as exc:
            self.shell.error(f"Windows did not accept the change: {exc}")
            self.startup.set(startup_enabled())

    def set_theme(self, value):
        self.put("theme", value)
        ctk.set_appearance_mode(value)

    def set_level(self, value):
        self.put("log_level", value)
        ui.apply_log_level(value)

    def restore(self):
        shell, village = self.shell, self.shell.village
        if not routing.is_admin():
            if shell.ask("Restoring needs administrator rights. Restart OfficeLink as administrator?"):
                shell.restart_as_admin()
            return
        if not shell.ask("Disconnect and undo every network change made by OfficeLink?"):
            return

        async def work():
            import asyncio
            await village.disconnect()
            return await asyncio.get_running_loop().run_in_executor(None, village.full.stop)

        shell.background(work(), lambda problem, error: shell.error(str(problem or error)) if problem or error
                         else shell.info("Normal networking is restored."))

    def tick(self):
        if self.shell.village.routed:
            text, colour = "Full Tunnel is active. Disconnect restores the network.", ui.TEXT
        elif routing.state_file().exists():
            text, colour = "Changes from an earlier session are not yet undone.", ui.BAD
        else:
            text, colour = "No pending network changes.", ui.MUTED
        self.pending.configure(text=text, text_color=colour)


class VillageLogs(ui.LogPage):
    def folder(self):
        return self.shell.village.dir


class About(ui.AboutPage):
    product = "OfficeLink OLT Village"
    description = ("Uses the office PC's broadband through OfficeLink's own encrypted tunnel. Tailscale carries the "
                   "connection between the two PCs. It does not create mobile data or make a slow link faster.")

    def components(self):
        vendor = routing.resource_dir() / "vendor"
        names = [("tun2socks 2.7.0 (MIT)", "tun2socks.exe"), ("Wintun 0.14.1", "wintun.dll")]
        return [f"{title}: {'present' if (vendor / file).exists() else 'MISSING'}" for title, file in names] + [
            "Python runtime, OpenSSL and CustomTkinter are built into the program"]


class VillageWindow(ui.Shell):
    def __init__(self, village, relaunch):
        super().__init__("OfficeLink Village", "Village", village.settings["theme"])
        self.village, self.relaunch = village, relaunch
        self.tailscale, self.direct_ip = {}, ""
        self.job, self._launch_after, self._ticks, self._closing = None, False, 0, False
        for key, page in (("dashboard", DashboardPage), ("mode", ModePage), ("apps", AppsPage),
                          ("pairing", PairingPage), ("diagnostics", VillageDiagnostics), ("settings", SettingsPage),
                          ("logs", VillageLogs), ("about", About)):
            self.add(key, page)
        self.protocol("WM_DELETE_WINDOW", self.close)

    @property
    def busy(self):
        return self.job is not None

    # --- actions ------------------------------------------------------------

    def connect(self, launch=False):
        village = self.village
        if self.job:
            return
        if not village.pairing():
            self.show("pairing")
            self.info("Paste the pairing code from the office PC first.")
            return
        mode = village.settings["mode"]
        if mode == "full" and not routing.is_admin():
            if self.ask("Full Tunnel needs administrator rights. Restart OfficeLink as administrator now?"):
                self.restart_as_admin()
            return
        self._launch_after = mode == "apps" and (launch or village.settings["launch_on_connect"])
        self.job = self.background(village.connect(mode), self._connected)

    def _connected(self, _result, error):
        self.job = None
        self._refresh_network()
        if error:
            log.error("connect failed: %r", error)
            self.error(str(error))
        elif self._launch_after and self.village.socks and self.village.selection.selected:
            self.launch_selected()

    def launch_selected(self):
        selected = list(self.village.selection.selected)
        if len(selected) > 5 and not self.ask(f"Open {len(selected)} applications?"):
            return

        def work():
            messages = []
            for path in selected:
                try:
                    messages.append(self.village.launch(path))
                except (ValueError, OSError) as exc:
                    log.warning("could not launch: %s", exc)
                    messages.append(f"NOT started: {exc}")
            return messages

        self.background(work, lambda messages, error: self.info("\n\n".join(messages or [str(error)])))

    def disconnect(self):
        if self.job:
            self.job.cancel()
        self.job = self.background(self.village.disconnect(), self._disconnected)

    def _disconnected(self, _result, error):
        self.job = None
        self._refresh_network()
        if error:
            self.error(str(error))

    def reconnect(self):
        if self.job:
            return
        if self.village.tunnel:
            self.job = self.background(self.village.disconnect(), lambda *_: (setattr(self, "job", None),
                                                                             self.connect()))
        else:
            self.connect()

    def restart_as_admin(self):
        self.village.save_settings()
        self.worker.submit(self.village.disconnect()).result(60)
        if self.relaunch():
            self.destroy()

    # --- refresh --------------------------------------------------------------

    def _refresh_network(self):
        def status(result, _error):
            self.tailscale = result or {}

        self.background(diagnostics.tailscale_status, status)
        self.background(fetch_public_ip, lambda ip, _error: setattr(self, "direct_ip", ip or ""))

    def tick(self):
        if self._ticks % 30 == 0:
            self._refresh_network()
        self._ticks += 1
        active = len(self.village.socks.clients) if self.village.socks else 0
        self.footer.configure(text=f"Mode: {MODE_NAMES[self.village.settings['mode']]}\n"
                                   f"Apps seen using office: {active}")

    def close(self):
        if self._closing:
            return
        self._closing = True
        if self.job:
            self.job.cancel()
        try:
            self.worker.submit(self.village.disconnect()).result(120)
        finally:
            self.destroy()


def run_gui(village, relaunch_as_admin):
    ui.apply_log_level(village.settings["log_level"])
    app = VillageWindow(village, relaunch_as_admin)
    if not common.single_instance("Village"):
        app.withdraw()
        app.info("OfficeLink Village is already running.")
        return
    village.recover()
    if routing.state_file().exists() and not routing.is_admin():
        if app.ask("Network changes from an earlier session were not undone.\n"
                   "Restart as administrator to restore them now?") and relaunch_as_admin():
            app.destroy()
            return
    if village.settings["connect_on_start"] and village.pairing() and village.settings["mode"] == "apps":
        app.after(800, app.connect)  # Full Tunnel is never switched on automatically
    app.run_loop("dashboard")
