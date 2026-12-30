"""Full-system routing on the village laptop (needs administrator rights).

tun2socks creates the Wintun adapter and turns captured packets into connections to
the local SOCKS5 server. The PowerShell scripts in Network/ change and restore routes.
"""
import ctypes
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

log = logging.getLogger("officelink")

ADAPTER = "OfficeLink"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class RoutingError(Exception):
    pass


def resource_dir() -> Path:
    """Folder holding route scripts and vendor binaries (source tree or packaged app)."""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "Network"
    return Path(__file__).resolve().parents[2] / "Network"


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def tailscale_exit_node_active() -> bool:
    try:
        out = subprocess.run(["tailscale", "status", "--json"], capture_output=True, timeout=10,
                             creationflags=NO_WINDOW).stdout
        return bool(json.loads(out).get("ExitNodeStatus"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def state_file() -> Path:
    """Exists exactly while there are network changes that still need undoing."""
    return Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "OfficeLink" / "state.json"


def tun2socks_command(exe: Path, socks_port: int) -> list:
    # tun2socks needs two dashes: "-loglevel" is read as a bundle of short flags and rejected.
    return [str(exe), "--device", f"tun://{ADAPTER}", "--proxy", f"socks5://127.0.0.1:{socks_port}",
            "--loglevel", "warn"]


def powershell(script: str, *args: str) -> str:
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell",
                       "v1.0", "powershell.exe")
    result = subprocess.run(
        [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
         str(resource_dir() / script), *args],
        capture_output=True, text=True, errors="replace", timeout=90, creationflags=NO_WINDOW)
    if result.returncode:
        raise RoutingError((result.stdout + result.stderr).strip() or f"{script} failed")
    for line in result.stdout.strip().splitlines():
        log.info("routing script %s: %s", script, line)
    return result.stdout.strip()


def _kill_with_parent(process: subprocess.Popen):
    """Put tun2socks in a job object: if this app dies, the adapter and its routes vanish."""
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel32.CreateJobObjectW(None, None)
    info = Extended()
    info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (job and kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
            and kernel32.AssignProcessToJobObject(job, int(process._handle))):
        raise RoutingError("Could not protect the tunnel process")
    return job


class FullTunnel:
    def __init__(self, log_dir: Path):
        self.log_dir = log_dir
        self.process = None
        self._job = None
        self._log = None

    @property
    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def preflight(self):
        if not is_admin():
            raise RoutingError("Full-system mode needs administrator rights.")
        vendor = resource_dir() / "vendor"
        for name in ("tun2socks.exe", "wintun.dll"):
            if not (vendor / name).exists():
                raise RoutingError(f"Missing {name}. Run Installer\\get_vendor.ps1.")
        if tailscale_exit_node_active():
            raise RoutingError("Turn off the Tailscale exit node first "
                               "(Tailscale tray icon > Exit node > None).")

    def start(self, server_ip: str, socks_port: int, dns: str = ""):
        """Blocking. Call only after the tunnel has been verified."""
        self.preflight()
        problem = self.stop()
        if problem:
            raise RoutingError(problem)
        vendor = resource_dir() / "vendor"
        self._log = open(self.log_dir / "tun2socks.log", "w", encoding="utf-8")
        try:
            self.process = subprocess.Popen(
                tun2socks_command(vendor / "tun2socks.exe", socks_port),
                cwd=vendor, stdout=self._log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
            self._job = _kill_with_parent(self.process)
            powershell("route_up.ps1", "-Adapter", ADAPTER, "-ServerIp", server_ip,
                       "-OwnerPid", str(os.getpid()), *(["-Dns", dns] if dns else []))
        except BaseException:
            self.stop()
            raise
        log.info("full-system routing enabled")

    def recover(self):
        """Undo what a crash or power cut left behind; never touches a live session."""
        if state_file().exists() and is_admin():
            try:
                powershell("route_down.ps1", "-IfStale")
            except (RoutingError, OSError, subprocess.SubprocessError) as exc:
                log.error("recovery problem: %s", exc)

    def stop(self):
        """Blocking and safe to call repeatedly. Returns a message if restoring failed."""
        problem = None
        if is_admin():
            try:
                powershell("route_down.ps1")
            except (RoutingError, OSError, subprocess.SubprocessError) as exc:
                log.error("rollback problem: %s", exc)
                problem = f"Network restore failed. Run RESTORE_NETWORK.bat. {exc}"
        if self.process:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
            self.process = None
            log.info("full-system routing disabled")
        if self._job:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self._job))
            self._job = None
        if self._log:
            self._log.close()
            self._log = None
        if problem:
            # The virtual adapter is gone now, so anything tied to it cannot block a retry.
            try:
                powershell("route_down.ps1")
                problem = None
            except (RoutingError, OSError, subprocess.SubprocessError) as exc:
                log.error("rollback retry failed: %s", exc)
        return problem
