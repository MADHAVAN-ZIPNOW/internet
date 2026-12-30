"""Paths, logging, settings and a background asyncio loop for the desktop apps."""
import asyncio
import ctypes
import json
import logging
import logging.handlers
import os
import sys
import threading
from pathlib import Path

log = logging.getLogger("officelink")


def data_dir(role: str) -> Path:
    base = os.environ.get("OFFICELINK_HOME") or os.path.join(os.environ.get("APPDATA") or str(Path.home()), "OfficeLink")
    path = Path(base) / role
    path.mkdir(parents=True, exist_ok=True)
    return path


def setup_logging(role: str) -> Path:
    path = data_dir(role) / "officelink.log"
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    from .logs import RedactFilter
    log.addFilter(RedactFilter())
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    return path


def load_json(path: Path, default: dict) -> dict:
    try:
        return {**default, **json.loads(path.read_text(encoding="utf-8"))}
    except (OSError, ValueError, TypeError):
        return dict(default)


def save_json(path: Path, obj: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def human_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.2f} {unit}"
        n /= 1024


_instances = {}


def single_instance(name: str) -> bool:
    """False if this program is already open. release_instance() gives the claim up."""
    if sys.platform != "win32":
        return True
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, f"Local\\OfficeLink{name}")
    if not handle or ctypes.get_last_error() == 183:  # access denied, or ERROR_ALREADY_EXISTS
        if handle:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
        return False
    _instances[name] = handle
    return True


def release_instance(name: str):
    handle = _instances.pop(name, None)
    if handle:
        ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(handle))


class LoopThread:
    """Runs asyncio in a background thread so Tkinter stays responsive."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def call(self, func, *args):
        self.loop.call_soon_threadsafe(func, *args)
