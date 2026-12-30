"""The office gateway application's screens."""
import collections
import time

import customtkinter as ctk

from officelink import common, diagnostics, logs, ui
from officelink.common import human_bytes, log

HISTORY = 120  # seconds shown in the traffic chart


def snapshot(office) -> list:
    """One dict per paired device with its live figures."""
    gateway, result = office.gateway, []
    for device, entry in list(office.devices.items()):
        stats = gateway.stats.get(device) if gateway else None
        online = bool(stats and stats["sessions"] and time.time() - stats["seen"] < 20)
        result.append({
            "id": device, "name": entry["name"], "online": online,
            "address": (stats or {}).get("address") or "-",
            "rtt": f"{stats['rtt']} ms" if online and stats["rtt"] is not None else "-",
            "streams": stats["streams"] if stats else 0,
            "up": stats["up"] if stats else 0, "down": stats["down"] if stats else 0,
            "seen": time.strftime("%H:%M:%S", time.localtime(stats["seen"])) if stats and stats["seen"] else "never"})
    return result


def state_colour(column, text):
    return {"Online": ui.GOOD, "Offline": ui.MUTED}.get(text)


class DashboardPage(ui.Page):
    title, icon = "Dashboard", "\uE80F"
    subtitle = "This PC's gateway: what is listening, who is connected and how much has moved."

    def build(self):
        app = self.shell
        head = ui.card(self.body)
        head.pack(fill="x", padx=5, pady=(0, 6))
        self.dot = ui.Dot(head)
        self.dot.widget.pack(side="left", padx=(18, 12))
        text = ctk.CTkFrame(head, fg_color="transparent")
        text.pack(side="left", fill="x", expand=True, pady=12)
        self.status = ui.label(text, "Stopped", 22, True)
        self.status.pack(fill="x")
        self.note = ui.label(text, "", 12, color=ui.MUTED)
        self.note.pack(fill="x")
        self.stop = ui.button(head, "Stop", app.stop_gateway, "secondary", 100)
        self.stop.pack(side="right", padx=(6, 16))
        self.start = ui.button(head, "Start", app.start_gateway, width=100)
        self.start.pack(side="right")
        widget, self.sharing = ui.switch(head, "Share internet", app.office.settings["sharing"], app.set_sharing)
        widget.pack(side="right", padx=14)
        self.tiles = ui.tiles(self.body, ("Gateway", "Port", "Connected devices", "Active tunnel sessions",
                                          "Received from village", "Sent to village", "Office internet",
                                          "Office public IP"))
        ui.label(self.body, "Recent connection activity", 14, True).pack(fill="x", padx=8, pady=(8, 2))
        self.recent = ui.Table(self.body, ("Time", "Type", "Event"), (130, 110, 560), per_page=5,
                               empty="No activity yet.")
        self.recent.frame.pack(fill="x", padx=5)

    def tick(self):
        office, gateway = self.shell.office, self.shell.office.gateway
        devices = snapshot(office)
        sharing = office.settings["sharing"]
        self.status.configure(text=("Running" if sharing else "Running, sharing is OFF") if gateway else "Stopped")
        self.dot.set(ui.GOOD if gateway and sharing else ui.WARN if gateway else ui.IDLE)
        self.note.configure(text=self.shell.note or (f"Village PCs connect to {office.settings['pair_host'] or '?'}"
                                                     f":{office.settings['port']}"))
        self.start.configure(state="disabled" if gateway else "normal")
        self.stop.configure(state="normal" if gateway else "disabled")
        self.tiles["Gateway"].set("Listening" if gateway else "Not listening", ui.GOOD if gateway else ui.TEXT)
        self.tiles["Port"].set(str(gateway.port if gateway else office.settings["port"]))
        self.tiles["Connected devices"].set(f"{sum(d['online'] for d in devices)} of {len(devices)}")
        self.tiles["Active tunnel sessions"].set(str(sum(d["streams"] for d in devices)))
        self.tiles["Received from village"].set(human_bytes(sum(d["up"] for d in devices)))
        self.tiles["Sent to village"].set(human_bytes(sum(d["down"] for d in devices)))
        ip = gateway.public_ip if gateway else ""
        self.tiles["Office internet"].set("Online" if ip else "Unknown", ui.GOOD if ip else ui.TEXT)
        self.tiles["Office public IP"].set(ip or "-")
        self.recent.set([(t[5:], group, message) for t, _l, group, message in logs.read(office.dir, 60)])


class DevicesPage(ui.Page):
    title, icon = "Connected Devices", "\uE7F4"
    subtitle = "Every paired village device. Removing one disconnects it and its pairing code stops working."

    def build(self):
        self.table = ui.Table(self.body, ("Device", "State", "Address", "Latency", "Sessions", "Last seen"),
                              (240, 90, 150, 90, 90, 100), per_page=10, badge=state_colour, on_select=self.pick,
                              empty="No devices yet. Create one on the Pairing page.")
        self.table.frame.pack(fill="x", padx=5)
        bar = ui.row(self.body, padx=5, pady=8)
        self.remove_button = ui.button(bar, "Remove device", self.remove, "danger", 150, state="disabled")
        self.remove_button.pack(side="left")
        self.chosen = ui.label(bar, "Click a device to select it.", 12, color=ui.MUTED)
        self.chosen.pack(side="left", padx=12)

    def pick(self, device):
        self.chosen.configure(text=f"Selected: {self.shell.office.devices[device]['name']}")
        self.remove_button.configure(state="normal")

    def remove(self):
        device = self.table.selected
        if device in self.shell.office.devices and self.shell.ask("Remove this device? It will be disconnected."):
            self.shell.remove_device(device)
            self.table.selected = None
            self.remove_button.configure(state="disabled")
            self.chosen.configure(text="Device removed.")
            self.tick()

    def tick(self):
        devices = snapshot(self.shell.office)
        self.table.set([(d["name"], "Online" if d["online"] else "Offline", d["address"], d["rtt"], d["streams"],
                         d["seen"]) for d in devices], [d["id"] for d in devices])


class PairingPage(ui.Page):
    title, icon = "Pairing", "\uE72E"
    subtitle = "Each village PC gets its own secret code. Anyone holding a code can use this internet connection."

    def build(self):
        bar = ui.row(self.body, padx=5, pady=(0, 8))
        self.name = ui.entry(bar, "Device name, for example Village laptop", 340)
        self.name.pack(side="left")
        ui.button(bar, "Create pairing code", self.create, width=170).pack(side="left", padx=8)
        self.table = ui.Table(self.body, ("Device", "Device ID"), (320, 240), per_page=5, on_select=self.show,
                              empty="No devices yet.")
        self.table.frame.pack(fill="x", padx=5)
        box = ui.card(self.body)
        box.pack(fill="x", padx=5, pady=8)
        self.caption = ui.label(box, "Create a code, or click a device above to show its code.", 13, True)
        self.caption.pack(fill="x", padx=16, pady=(10, 4))
        self.code = ctk.CTkTextbox(box, height=76, font=ctk.CTkFont("Consolas", 12), wrap="char",
                                   fg_color=ui.CARD_HOVER, text_color=ui.TEXT)
        self.code.pack(fill="x", padx=16)
        self.code.configure(state="disabled")
        bar = ui.row(box, padx=16, pady=10)
        ui.button(bar, "Copy", self.copy, width=90).pack(side="left")
        ui.button(bar, "Save to file", self.save, "secondary").pack(side="left", padx=8)
        ui.button(bar, "Hide code", self.hide, "secondary").pack(side="left")
        self.value = ""

    def _display(self, text):
        self.code.configure(state="normal")
        self.code.delete("1.0", "end")
        self.code.insert("1.0", text)
        self.code.configure(state="disabled")

    def create(self):
        office = self.shell.office
        if not office.settings["pair_host"]:
            self.shell.error("Enter this PC's Tailscale address on the Configuration page first.")
            return
        device = office.add_device(self.name.get() or "Village laptop")
        self.name.delete(0, "end")
        self.tick()
        self.table.selected = device
        self.show(device)

    def show(self, device):
        try:
            self.value = self.shell.office.pairing_code(device)
        except ValueError as exc:
            self.shell.error(str(exc))
            return
        self.caption.configure(text=f"Pairing code for {self.shell.office.devices[device]['name']} (keep it private)")
        self._display(self.value)

    def hide(self):
        self.value = ""
        self._display("")
        self.caption.configure(text="Create a code, or click a device above to show its code.")

    def copy(self):
        if self.value:
            self.shell.clipboard_clear()
            self.shell.clipboard_append(self.value)
            self.caption.configure(text="Copied. Send it to yourself privately.")

    def save(self):
        if not self.value:
            return
        from tkinter import filedialog
        target = filedialog.asksaveasfilename(parent=self.shell, defaultextension=".olt",
                                              initialfile="village-pairing.olt", filetypes=[("Pairing code", "*.olt")])
        if target:
            try:
                with open(target, "w", encoding="utf-8") as handle:
                    handle.write(self.value)
                self.shell.info("Saved. The file contains a secret: delete it after importing it on the laptop.")
            except OSError as exc:
                self.shell.error(f"Could not save: {exc}")

    def shown(self):
        self.hide()

    def tick(self):
        devices = self.shell.office.devices
        self.table.set([(entry["name"], device) for device, entry in devices.items()], list(devices))


class TrafficPage(ui.Page):
    title, icon = "Traffic", "\uE9D2"
    subtitle = "Data carried for village devices since the gateway started."

    def build(self):
        self.tiles = ui.tiles(self.body, ("From village now", "To village now", "Total from village",
                                          "Total to village"))
        box = ui.card(self.body)
        box.pack(fill="x", padx=5, pady=6)
        self.scale = ui.label(box, "Last two minutes", 12, color=ui.MUTED)
        self.scale.pack(fill="x", padx=16, pady=(8, 0))
        self.chart = ctk.CTkCanvas(box, height=170, highlightthickness=0)
        self.chart.pack(fill="x", padx=16, pady=(4, 12))
        self.table = ui.Table(self.body, ("Device", "State", "From device", "To device"), (300, 90, 170, 170),
                              per_page=4, badge=state_colour)
        self.table.frame.pack(fill="x", padx=5)

    def tick(self):
        devices, history = snapshot(self.shell.office), self.shell.history
        up, down = history[-1] if history else (0, 0)
        self.tiles["From village now"].set(f"{human_bytes(up)}/s", "#22A866" if up else ui.TEXT)
        self.tiles["To village now"].set(f"{human_bytes(down)}/s", "#4F7CFF" if down else ui.TEXT)
        self.tiles["Total from village"].set(human_bytes(sum(d["up"] for d in devices)))
        self.tiles["Total to village"].set(human_bytes(sum(d["down"] for d in devices)))
        self.table.set([(d["name"], "Online" if d["online"] else "Offline", human_bytes(d["up"]),
                         human_bytes(d["down"])) for d in devices])
        self.draw()

    def draw(self):
        dark = ctk.get_appearance_mode() == "Dark"
        self.chart.configure(bg=ui.CARD[1 if dark else 0])
        self.chart.delete("all")
        width, height = max(self.chart.winfo_width(), 100), max(self.chart.winfo_height(), 60)
        history = list(self.shell.history)
        peak = max([1024] + [value for pair in history for value in pair])
        for fraction in (0.25, 0.5, 0.75, 1.0):
            y = height - fraction * (height - 6) - 1
            self.chart.create_line(0, y, width, y, fill=ui.LINE[1 if dark else 0])
        for index, colour in enumerate(("#22A866", "#4F7CFF")):
            points = []
            for position, pair in enumerate(history):
                x = width - (len(history) - 1 - position) * width / (HISTORY - 1)
                points += [x, height - pair[index] / peak * (height - 6) - 1]
            if len(points) >= 4:
                self.chart.create_line(*points, fill=colour, width=2)
        self.scale.configure(text=f"Last two minutes  ·  top line = {human_bytes(peak)}/s  ·  "
                                  f"green: from village, blue: to village")


class ConfigPage(ui.Page):
    title, icon = "Configuration", "\uE9E9"
    subtitle = "Gateway network settings. Apply restarts the gateway; connected devices reconnect."

    def build(self):
        office = self.shell.office
        box = ui.card(self.body)
        box.pack(fill="x", padx=5)
        self.fields = {}
        for key, title, hint in (("pair_host", "Office address for village PCs", "This PC's Tailscale IP"),
                                 ("port", "Port", "8765 unless you changed the firewall rule"),
                                 ("bind", "Listen on", "0.0.0.0 listens on every network adapter")):
            line = ui.row(box, padx=16, pady=6)
            ui.label(line, title, width=240).pack(side="left")
            field = ui.entry(line, "", 220)
            field.insert(0, str(office.settings[key]))
            field.pack(side="left")
            ui.label(line, hint, 11, color=ui.MUTED).pack(side="left", padx=10)
            self.fields[key] = field
        widget, self.lan = ui.switch(box, "Also let village devices reach the office network (LAN)",
                                     office.settings["allow_lan"], lambda _v: None)
        widget.pack(anchor="w", padx=16, pady=6)
        ui.label(box, "Changing the port also needs a firewall rule for it: run INSTALL_OFFICE.bat again with "
                      "-Port.", 11, color=ui.MUTED).pack(fill="x", padx=16)
        ui.button(box, "Apply", self.apply, width=110).pack(anchor="w", padx=16, pady=12)

    def apply(self):
        office = self.shell.office
        try:
            port = int(self.fields["port"].get())
            if not 0 < port < 65536:
                raise ValueError
        except ValueError:
            self.shell.error("The port must be a number from 1 to 65535.")
            return
        import ipaddress
        bind = self.fields["bind"].get().strip()
        try:
            ipaddress.IPv4Address(bind)
        except ValueError:
            self.shell.error("'Listen on' must be an IPv4 address, such as 0.0.0.0.")
            return
        office.settings.update(port=port, bind=bind, pair_host=self.fields["pair_host"].get().strip(),
                               allow_lan=self.lan.get())
        office.save()
        log.info("gateway configuration changed")
        if office.gateway:
            self.shell.restart_gateway()
        self.shell.info("Configuration saved.")


class OfficeDiagnostics(ui.DiagnosticsPage):
    def checks(self):
        return diagnostics.office(self.shell.office)


class SecurityLogs(ui.LogPage):
    title, icon = "Security Logs", "\uE7C3"
    subtitle = "Authentication and gateway events. Choose All to see everything. Secrets are never shown."
    default_group = "Authentication"

    def folder(self):
        return self.shell.office.dir


class SettingsPage(ui.Page):
    title, icon = "Settings", "\uE713"
    subtitle = "Saved immediately."

    def build(self):
        office = self.shell.office
        box = ui.card(self.body)
        box.pack(fill="x", padx=5)
        for key, text in (("autostart", "Start the gateway when this program opens"),
                          ("keep_awake", "Keep this PC awake while the gateway runs")):
            widget, _ = ui.switch(box, text, office.settings[key], lambda v, k=key: self.put(k, v))
            widget.pack(anchor="w", padx=16, pady=8)
        for text, values, key, command in (("Theme", ["dark", "light", "system"], "theme", self.set_theme),
                                           ("Logging level", ["INFO", "DEBUG", "WARNING"], "log_level",
                                            self.set_level)):
            line = ui.row(box, padx=16, pady=6)
            ui.label(line, text, width=240).pack(side="left")
            ui.option(line, values, office.settings[key], command).pack(side="left")
        ui.label(box, "The installer adds a shortcut that opens OfficeLink Office when you sign in to Windows.",
                 11, color=ui.MUTED).pack(fill="x", padx=16, pady=(6, 14))

    def put(self, key, value):
        self.shell.office.settings[key] = value
        self.shell.office.save()
        if key == "keep_awake":
            self.shell.apply_awake()

    def set_theme(self, value):
        self.put("theme", value)
        ctk.set_appearance_mode(value)

    def set_level(self, value):
        self.put("log_level", value)
        ui.apply_log_level(value)


class About(ui.AboutPage):
    product = "OfficeLink OLT Office"
    description = ("Lets paired village PCs use this PC's internet connection through an authenticated TLS tunnel. "
                   "Needs no administrator rights while running and changes no Windows network settings.")

    def components(self):
        return ["OfficeLink gateway (TLS 1.3, TCP and UDP forwarding)",
                "Python runtime, OpenSSL, cryptography and CustomTkinter are built into the program"]


class OfficeWindow(ui.Shell):
    def __init__(self, office, keep_awake):
        super().__init__("OfficeLink Office", "Office gateway", office.settings["theme"])
        self.office, self.keep_awake = office, keep_awake
        self.note, self.history = "", collections.deque(maxlen=HISTORY)
        self._last = None
        for key, page in (("dashboard", DashboardPage), ("devices", DevicesPage), ("pairing", PairingPage),
                          ("traffic", TrafficPage), ("config", ConfigPage), ("diagnostics", OfficeDiagnostics),
                          ("logs", SecurityLogs), ("settings", SettingsPage), ("about", About)):
            self.add(key, page)
        self.protocol("WM_DELETE_WINDOW", self.close)

    def apply_awake(self):
        self.keep_awake(bool(self.office.gateway) and self.office.settings["keep_awake"])

    def start_gateway(self):
        if self.office.gateway:
            return
        try:
            self.worker.submit(self.office.start()).result(20)
            self.note = ""
        except Exception as exc:
            log.exception("could not start")
            self.note = "Could not start the gateway."
            self.error(f"Could not start the gateway:\n{exc}")
        self.apply_awake()

    def stop_gateway(self):
        self.worker.submit(self.office.stop()).result(20)
        self.apply_awake()

    def restart_gateway(self):
        self.stop_gateway()
        self.start_gateway()

    def set_sharing(self, enabled):
        self.office.settings["sharing"] = enabled
        self.office.save()
        if self.office.gateway:
            self.worker.call(self.office.gateway.set_sharing, enabled)

    def remove_device(self, device):
        async def work():
            self.office.remove_device(device)

        self.worker.submit(work()).result(10)

    def tick(self):
        gateway = self.office.gateway
        totals = (sum(s["up"] for s in list(gateway.stats.values())),
                  sum(s["down"] for s in list(gateway.stats.values()))) if gateway else (0, 0)
        now = time.monotonic()
        if self._last:
            then, up, down = self._last
            elapsed = max(now - then, 0.001)
            self.history.append((max(totals[0] - up, 0) / elapsed, max(totals[1] - down, 0) / elapsed))
        self._last = (now, *totals)
        self.footer.configure(text=f"Gateway: {'listening' if gateway else 'stopped'}")

    def close(self):
        gateway = self.office.gateway
        if gateway and any(s["sessions"] for s in list(gateway.stats.values())) and not self.ask(
                "A village device is connected. Closing stops sharing for it. Close?"):
            return
        try:
            self.stop_gateway()
        finally:
            self.destroy()


def run_gui(office, keep_awake):
    ui.apply_log_level(office.settings["log_level"])
    app = OfficeWindow(office, keep_awake)
    if not common.single_instance("Office"):
        app.withdraw()
        app.info("OfficeLink Office is already running. Look on the taskbar.")
        return
    if office.settings["autostart"]:
        app.after(300, app.start_gateway)
    app.run_loop("dashboard")
