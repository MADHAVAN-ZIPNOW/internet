"""Shared window, theme and widgets for both desktop programs."""
import asyncio
import logging
import threading
import tkinter as tk
from concurrent.futures import Future
from tkinter import filedialog, messagebox

import customtkinter as ctk

from . import __version__, common, logs

# (light, dark)
BG = ("#F2F4F8", "#0E1320")
SIDEBAR = ("#E6EAF3", "#0A0E18")
CARD = ("#FFFFFF", "#161D2E")
CARD_HOVER = ("#EEF2FB", "#1E2740")
LINE = ("#D9DFEB", "#242E47")
TEXT = ("#111827", "#E8ECF6")
MUTED = ("#5A657A", "#8C97B0")
ACCENT = ("#3B63E6", "#4F7CFF")
ACCENT_HOVER = ("#2F52C7", "#3E68E0")
GOOD, WARN, BAD = "#22A866", "#D99308", "#DF4B50"
IDLE = "#7A859C"
ON_ACCENT = "#FFFFFF"

FONT = "Segoe UI"
ICONS = "Segoe MDL2 Assets"  # ships with Windows 10 and 11
STATUS_COLOURS = {"PASS": GOOD, "FAIL": BAD, "NOT TESTED": IDLE}


def font(size=13, bold=False):
    return ctk.CTkFont(FONT, size, "bold" if bold else "normal")


def label(master, text="", size=13, bold=False, color=TEXT, **kwargs):
    kwargs.setdefault("anchor", "w")
    return ctk.CTkLabel(master, text=text, font=font(size, bold), text_color=color, **kwargs)


def button(master, text, command, kind="primary", width=120, **kwargs):
    styles = {
        "primary": dict(fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=ON_ACCENT),
        "secondary": dict(fg_color=CARD_HOVER, hover_color=LINE, text_color=TEXT),
        "danger": dict(fg_color=BAD, hover_color="#B83B40", text_color=ON_ACCENT),
    }
    return ctk.CTkButton(master, text=text, command=command, width=width, height=34, corner_radius=9,
                         font=font(13, True), **{**styles[kind], **kwargs})


def entry(master, placeholder="", width=200, **kwargs):
    return ctk.CTkEntry(master, placeholder_text=placeholder, width=width, height=34, corner_radius=9,
                        fg_color=CARD, border_color=LINE, text_color=TEXT, font=font(), **kwargs)


def card(master, **kwargs):
    kwargs.setdefault("fg_color", CARD)
    return ctk.CTkFrame(master, corner_radius=14, **kwargs)


def row(master, **pack):
    frame = ctk.CTkFrame(master, fg_color="transparent")
    frame.pack(fill="x", **pack)
    return frame


class Tile:
    """A small card with a caption and a value."""

    def __init__(self, master, caption, size=18):
        self.frame = card(master)
        label(self.frame, caption.upper(), 11, True, MUTED).pack(fill="x", padx=14, pady=(10, 0))
        self.value = label(self.frame, "-", size, True)
        self.value.pack(fill="x", padx=14, pady=(2, 10))

    def set(self, text, color=TEXT):
        if self.value.cget("text") != text or self.value.cget("text_color") != color:
            self.value.configure(text=text, text_color=color)


def tiles(master, captions, columns=4, **pack):
    grid = ctk.CTkFrame(master, fg_color="transparent")
    grid.pack(**{"fill": "x", **pack})
    made = {}
    for index, caption in enumerate(captions):
        tile = Tile(grid, caption)
        tile.frame.grid(row=index // columns, column=index % columns, sticky="nsew", padx=5, pady=5)
        made[caption] = tile
    for column in range(columns):
        grid.columnconfigure(column, weight=1, uniform="tiles")
    return made


class Dot:
    """Status light; pulses while something is in progress."""

    def __init__(self, master, size=16):
        self.widget = ctk.CTkFrame(master, width=size, height=size, corner_radius=size // 2, fg_color=IDLE)
        self.colour, self.pulsing, self._on = IDLE, False, True
        self._tick()

    def set(self, colour, pulsing=False):
        self.colour, self.pulsing = colour, pulsing
        if not pulsing:
            self.widget.configure(fg_color=colour)

    def _tick(self):
        if not self.widget.winfo_exists():
            return
        if self.pulsing:
            self._on = not self._on
            self.widget.configure(fg_color=self.colour if self._on else LINE)
        self.widget.after(450, self._tick)


class Table:
    """A fixed page of rows with Previous / Next underneath, so nothing needs scrolling."""

    def __init__(self, master, headers, widths, per_page=8, on_select=None, badge=None, empty="Nothing yet."):
        self.widths, self.per_page, self.on_select = widths, per_page, on_select
        self.badge, self.empty = badge, empty
        self.rows, self.keys, self.page, self.selected = [], [], 0, None
        self.frame = card(master)
        head = row(self.frame, padx=10, pady=(8, 2))
        for text, width in zip(headers, widths):
            label(head, text.upper(), 11, True, MUTED, width=width).pack(side="left", padx=4)
        self.lines = []
        for index in range(per_page):
            line = ctk.CTkFrame(self.frame, fg_color="transparent", corner_radius=8, height=30)
            line.pack(fill="x", padx=10, pady=1)
            cells = []
            for width in widths:
                cell = label(line, "", 12, width=width, height=26)
                cell.pack(side="left", padx=4)
                cell.bind("<Button-1>", lambda _e, i=index: self._click(i))
                cells.append(cell)
            line.bind("<Button-1>", lambda _e, i=index: self._click(i))
            self.lines.append((line, cells))
        foot = row(self.frame, padx=10, pady=(4, 8))
        self.next = button(foot, "Next", lambda: self.turn(1), "secondary", 84)
        self.next.pack(side="right")
        self.info = label(foot, "", 12, color=MUTED)
        self.info.pack(side="right", padx=10)
        self.prev = button(foot, "Previous", lambda: self.turn(-1), "secondary", 84)
        self.prev.pack(side="right")

    def _click(self, index):
        position = self.page * self.per_page + index
        if self.on_select and position < len(self.rows):
            self.selected = self.keys[position]
            self.draw()
            self.on_select(self.selected)

    def turn(self, step):
        self.page += step
        self.draw()

    def set(self, rows, keys=None):
        keys = keys if keys is not None else list(range(len(rows)))
        if rows != self.rows or keys != self.keys:
            self.rows, self.keys = list(rows), list(keys)
            self.draw()

    def draw(self):
        pages = max(1, (len(self.rows) + self.per_page - 1) // self.per_page)
        self.page = min(max(self.page, 0), pages - 1)
        start = self.page * self.per_page
        for index, (line, cells) in enumerate(self.lines):
            position = start + index
            values = self.rows[position] if position < len(self.rows) else None
            if values is None:
                values = (self.empty,) if not self.rows and index == 0 else ()
            chosen = self.on_select and position < len(self.keys) and self.keys[position] == self.selected
            line.configure(fg_color=CARD_HOVER if chosen else "transparent")
            for column, cell in enumerate(cells):
                text = str(values[column]) if column < len(values) else ""
                colour = self.badge(column, text) if self.badge else None
                limit = max(6, self.widths[column] // 6)
                if len(text) > limit and len(self.widths) > 1:
                    text = text[:limit - 1] + "…"
                cell.configure(text=text, text_color=colour or TEXT)
        self.info.configure(text=f"Page {self.page + 1} of {pages}  ·  {len(self.rows)} item(s)")
        self.prev.configure(state="normal" if self.page else "disabled")
        self.next.configure(state="normal" if self.page < pages - 1 else "disabled")


class Page:
    """Base for one screen. Subclasses fill self.body and may override shown() and tick()."""

    title, subtitle, icon = "", "", ""

    def __init__(self, shell):
        self.shell = shell
        self.frame = ctk.CTkFrame(shell.area, fg_color="transparent")
        label(self.frame, self.title, 24, True).pack(fill="x", padx=5)
        label(self.frame, self.subtitle, 12, color=MUTED).pack(fill="x", padx=5, pady=(0, 6))
        self.body = ctk.CTkFrame(self.frame, fg_color="transparent")
        self.body.pack(fill="both", expand=True)
        self.build()

    def build(self):
        pass

    def shown(self):
        pass

    def tick(self):
        pass


class Shell(ctk.CTk):
    """Main window: navigation on the left, one page on the right."""

    def __init__(self, title, product, theme="dark"):
        ctk.set_appearance_mode(theme)
        super().__init__(fg_color=BG)
        self.title(f"{title} {__version__}")
        scale = self._get_window_scaling()
        width = min(1100, int(self.winfo_screenwidth() / scale) - 40)
        height = min(690, int(self.winfo_screenheight() / scale) - 80)
        left = max(0, int((self.winfo_screenwidth() - width * scale) / 2))
        self.geometry(f"{width}x{height}+{left}+0")
        self.minsize(min(980, width), min(620, height))
        self.worker = common.LoopThread()
        self.pages, self.current, self._items = {}, None, {}
        side = ctk.CTkFrame(self, width=190, corner_radius=0, fg_color=SIDEBAR)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        label(side, "OfficeLink OLT", 19, True).pack(fill="x", padx=18, pady=(18, 0))
        label(side, f"{product}  ·  v{__version__}", 11, color=MUTED).pack(fill="x", padx=18, pady=(0, 14))
        self.side = side
        self.area = ctk.CTkFrame(self, fg_color="transparent")
        self.area.pack(side="left", fill="both", expand=True, padx=14, pady=12)
        self.footer = label(side, "", 11, color=MUTED, wraplength=160, justify="left")
        self.footer.pack(side="bottom", fill="x", padx=18, pady=12)

    def add(self, key, page_class):
        page = self.pages[key] = page_class(self)
        item = ctk.CTkFrame(self.side, fg_color="transparent", corner_radius=9, height=38, cursor="hand2")
        item.pack(fill="x", padx=10, pady=1)
        item.pack_propagate(False)
        glyph = ctk.CTkLabel(item, text=page_class.icon, font=ctk.CTkFont(ICONS, 15), text_color=MUTED, width=24)
        glyph.pack(side="left", padx=(10, 8))
        text = label(item, page_class.title, 13)
        text.pack(side="left", fill="x", expand=True)
        for widget in (item, glyph, text):
            widget.bind("<Button-1>", lambda _e, k=key: self.show(k))
            widget.bind("<Enter>", lambda _e, k=key: self._hover(k, True))
            widget.bind("<Leave>", lambda _e, k=key: self._hover(k, False))
        self._items[key] = (item, glyph, text)

    def _hover(self, key, inside):
        if key != self.current:
            self._items[key][0].configure(fg_color=CARD_HOVER if inside else "transparent")

    def show(self, key):
        if self.current:
            self.pages[self.current].frame.pack_forget()
        self.current = key
        for name, (item, glyph, text) in self._items.items():
            active = name == key
            item.configure(fg_color=ACCENT if active else "transparent")
            glyph.configure(text_color=ON_ACCENT if active else MUTED)
            text.configure(text_color=ON_ACCENT if active else TEXT)
        page = self.pages[key]
        page.frame.pack(fill="both", expand=True)
        page.shown()
        page.tick()

    def run_loop(self, first):
        self.show(first)
        self._every_second()
        self.mainloop()

    def _every_second(self):
        try:
            self.tick()
            if self.current:
                self.pages[self.current].tick()
        except Exception:  # a drawing problem must not stop the refresh
            logging.getLogger("officelink").exception("refresh failed")
        self.after(1000, self._every_second)

    def tick(self):
        pass

    def background(self, work, done=None):
        """Run a coroutine or a blocking function off the UI thread; done(result, error) runs on it."""
        if asyncio.iscoroutine(work):
            future = self.worker.submit(work)
        else:
            future = Future()

            def target():
                try:
                    future.set_result(work())
                except BaseException as exc:
                    future.set_exception(exc)

            threading.Thread(target=target, daemon=True).start()

        def poll():
            if not future.done():
                self.after(100, poll)
            elif done:
                if future.cancelled():
                    done(None, None)
                else:
                    done(None if future.exception() else future.result(), future.exception())

        self.after(50, poll)
        return future

    def info(self, text):
        messagebox.showinfo("OfficeLink", text, parent=self)

    def error(self, text):
        messagebox.showerror("OfficeLink", text, parent=self)

    def ask(self, text) -> bool:
        return messagebox.askyesno("OfficeLink", text, parent=self)


class LogPage(Page):
    title, icon = "Logs", "\uE7C3"
    subtitle = "Connection, authentication, routing and recovery events. Secrets are never shown."
    default_group = "All"

    def build(self):
        bar = row(self.body, padx=5, pady=(0, 8))
        self.query = entry(bar, "Search logs", 240)
        self.query.pack(side="left")
        self.query.bind("<KeyRelease>", lambda _e: self.filter())
        self.group = ctk.CTkOptionMenu(bar, values=list(logs.CATEGORIES), command=lambda _v: self.filter(),
                                       width=160, height=34, font=font(), fg_color=CARD_HOVER, text_color=TEXT,
                                       button_color=CARD_HOVER, button_hover_color=LINE)
        self.group.set(self.default_group)
        self.group.pack(side="left", padx=8)
        button(bar, "Refresh", self.shown, "secondary", 90).pack(side="left")
        button(bar, "Export", self.export, "secondary", 90).pack(side="left", padx=8)
        self.table = Table(self.body, ("Time", "Type", "Event"), (130, 100, 570), per_page=12,
                           on_select=self.detail, empty="No matching events.")
        self.table.frame.pack(fill="x", padx=5)
        self.full = label(self.body, "Click an event to read all of it.", 12, color=MUTED, wraplength=820,
                          justify="left")
        self.full.pack(fill="x", padx=8, pady=6)
        self.entries, self.matches = [], []

    def folder(self):
        raise NotImplementedError

    def shown(self):
        self.entries = logs.read(self.folder())
        self.filter()

    def filter(self):
        self.matches = logs.search(self.entries, self.query.get(), self.group.get())
        self.table.set([(t[5:], group, message) for t, _level, group, message in self.matches])

    def detail(self, index):
        when, level, group, message = self.matches[index]
        self.full.configure(text=f"{when}  {level}  {group}:  {message}"[:500])

    def export(self):
        target = filedialog.asksaveasfilename(parent=self.shell, defaultextension=".txt",
                                              initialfile="officelink-log.txt", filetypes=[("Text", "*.txt")])
        if target:
            from pathlib import Path
            try:
                logs.export(self.matches[::-1], Path(target))
                self.shell.info(f"Saved {len(self.matches)} events to:\n{target}")
            except OSError as exc:
                self.shell.error(f"Could not save the file: {exc}")


class DiagnosticsPage(Page):
    title, icon = "Diagnostics", "\uE9D9"
    subtitle = "PASS means checked just now. NOT TESTED means it could not be checked in the current state."

    def build(self):
        bar = row(self.body, padx=5, pady=(0, 8))
        self.run_button = button(bar, "Run Diagnostics", self.run, width=170)
        self.run_button.pack(side="left")
        self.summary = label(bar, "Not run yet.", 12, color=MUTED)
        self.summary.pack(side="left", padx=12)
        self.table = Table(self.body, ("Check", "Result", "Detail"), (200, 90, 510), per_page=11,
                           badge=lambda column, text: STATUS_COLOURS.get(text) if column == 1 else None,
                           on_select=self.detail, empty="Press Run Diagnostics.")
        self.table.frame.pack(fill="x", padx=5)
        self.full = label(self.body, "", 12, color=MUTED, wraplength=820, justify="left")
        self.full.pack(fill="x", padx=8, pady=6)
        self.results = []

    def checks(self):
        """Return the coroutine that produces [(name, status, detail)]."""
        raise NotImplementedError

    def detail(self, index):
        self.full.configure(text="{}: {}".format(self.results[index][0], self.results[index][2]))

    def run(self):
        self.run_button.configure(state="disabled", text="Checking...")
        self.summary.configure(text="This can take up to a minute.")

        def done(results, error):
            self.run_button.configure(state="normal", text="Run Diagnostics")
            if error or results is None:
                self.summary.configure(text=f"Diagnostics failed: {error}")
                return
            self.results = results
            self.table.set([tuple(r) for r in results])
            count = lambda status: sum(1 for r in results if r[1] == status)
            self.summary.configure(
                text=f"{count('PASS')} passed, {count('FAIL')} failed, {count('NOT TESTED')} not tested.")
            logging.getLogger("officelink").info("diagnostics: %d passed, %d failed, %d not tested",
                                                 count("PASS"), count("FAIL"), count("NOT TESTED"))

        self.shell.background(self.checks(), done)


class AboutPage(Page):
    title, icon = "About", "\uE946"
    subtitle = "Product and build information."
    product = description = ""

    def components(self):
        return []

    def build(self):
        box = card(self.body)
        box.pack(fill="x", padx=5, pady=5)
        label(box, f"{self.product} {__version__}", 20, True).pack(fill="x", padx=18, pady=(14, 2))
        label(box, self.description, 13, color=MUTED, wraplength=780, justify="left").pack(fill="x", padx=18, pady=(0, 14))
        for heading, lines in (("Security", ["TLS 1.3 with the office certificate pinned by the pairing code",
                                             "A separate 256-bit key per device, proved with HMAC-SHA256",
                                             "Secrets stored with Windows DPAPI; the local proxy listens on this PC only"]),
                               ("Installed components", self.components()),
                               ("Build", [build_info()])):
            box = card(self.body)
            box.pack(fill="x", padx=5, pady=5)
            label(box, heading, 14, True).pack(fill="x", padx=18, pady=(10, 2))
            label(box, "\n".join(lines), 12, color=MUTED, justify="left").pack(fill="x", padx=18, pady=(0, 10))


def build_info() -> str:
    try:
        from ._build import BUILD
    except ImportError:
        BUILD = "Running from source"
    return BUILD


def apply_log_level(name: str):
    logging.getLogger("officelink").setLevel(getattr(logging, name, logging.INFO))


def option(master, values, current, command, width=160):
    menu = ctk.CTkOptionMenu(master, values=values, command=command, width=width, height=32, font=font(),
                             fg_color=CARD_HOVER, text_color=TEXT, button_color=CARD_HOVER,
                             button_hover_color=LINE)
    menu.set(current)
    return menu


def switch(master, text, value, command):
    variable = tk.BooleanVar(value=value)
    widget = ctk.CTkSwitch(master, text=text, variable=variable, font=font(), text_color=TEXT,
                           progress_color=ACCENT, command=lambda: command(variable.get()))
    return widget, variable
