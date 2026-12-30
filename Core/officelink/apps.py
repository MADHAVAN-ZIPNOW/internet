"""Application picker: find Windows programs, say honestly how each can use the office, start it.

Windows has no built-in way to send one chosen program through a proxy. OfficeLink
therefore starts supported programs already pointed at its local SOCKS5 server.
Everything else is reported as unsupported instead of pretending.
"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

from . import common

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

CHROMIUM_BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "vivaldi.exe", "opera.exe", "chromium.exe"}
TERMINALS = {"cmd.exe", "powershell.exe", "pwsh.exe", "curl.exe", "git.exe", "git-bash.exe", "git-cmd.exe",
             "windowsterminal.exe", "wt.exe"}
MANUAL = {"telegram.exe": "In Telegram: Settings > Advanced > Connection type > SOCKS5, server 127.0.0.1, "
                          "port {port}."}
IGNORED = ("unins", "uninstall", "setup", "update.exe", "crashpad", "officelink")

# kind -> (label shown in the table, can it be selected, explanation)
SUPPORT = {
    "chromium": ("Full", True, "Opens in a separate OfficeLink profile that uses the office for all web traffic. "
                               "Your normal window keeps your normal internet."),
    "firefox": ("Full", True, "Opens in a separate OfficeLink profile with the proxy and remote DNS set."),
    "electron": ("Partial", True, "Web requests use the office. Background parts of the app (updaters, "
                                  "extensions) may not. Close the app completely before launching it here."),
    "terminal": ("Tools", True, "Opens a console where curl and git use the office. Other commands may not."),
    "manual": ("Manual", True, "You must enter the proxy inside the app once."),
    "unsupported": ("No", False, "This program has no proxy setting OfficeLink can control. Use Full Tunnel for it."),
    "missing": ("Missing", False, "The file is no longer there."),
}


def key_of(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def validate_exe(path: str) -> str:
    """Return the cleaned path, or raise ValueError saying what is wrong."""
    cleaned = str(path).strip().strip('"')
    if not cleaned:
        raise ValueError("Enter the path of a program.")
    file = Path(os.path.expandvars(cleaned))
    if file.suffix.lower() != ".exe":
        raise ValueError("Choose a program file ending in .exe.")
    if not file.is_absolute() or not file.is_file():
        raise ValueError(f"No program exists at:\n{cleaned}")
    return os.path.normpath(str(file))


def classify(path: str) -> str:
    file = Path(path)
    name = file.name.lower()
    if not file.is_file():
        return "missing"
    if "\\windowsapps\\" in str(file).lower():
        return "unsupported"  # Store apps cannot be started with options
    if name in CHROMIUM_BROWSERS:
        return "chromium"
    if name == "firefox.exe":
        return "firefox"
    if name in TERMINALS:
        return "terminal"
    if name in MANUAL:
        return "manual"
    resources = file.parent / "resources"
    if (resources / "app.asar").is_file() or (resources / "app" / "package.json").is_file():
        return "electron"
    if (file.parent / "resources.pak").is_file() and name == "code.exe":
        return "electron"
    # VS Code keeps resources in a versioned sub-folder next to Code.exe.
    if name == "code.exe" and any(file.parent.glob("*/resources/app/package.json")):
        return "electron"
    return "unsupported"


# --- discovery ----------------------------------------------------------------

def _description(path: str) -> str:
    """The product description stored inside the program file."""
    try:
        version = ctypes.WinDLL("version")
        size = version.GetFileVersionInfoSizeW(path, None)
        if not size:
            return ""
        data = ctypes.create_string_buffer(size)
        version.GetFileVersionInfoW(path, 0, size, data)
        pointer, length = ctypes.c_void_p(), wintypes.UINT()
        if not version.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(pointer),
                                      ctypes.byref(length)) or length.value < 4:
            return ""
        language, page = ctypes.cast(pointer, ctypes.POINTER(wintypes.WORD * 2)).contents
        block = f"\\StringFileInfo\\{language:04x}{page:04x}\\FileDescription"
        if not version.VerQueryValueW(data, block, ctypes.byref(pointer), ctypes.byref(length)) or not length.value:
            return ""
        return ctypes.wstring_at(pointer, length.value).rstrip("\0").strip()
    except (OSError, AttributeError, ValueError):
        return ""


def process_path(pid: int) -> str:
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buffer, size = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
        ok = kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
        return buffer.value if ok else ""
    finally:
        kernel32.CloseHandle(handle)


def running_paths() -> list:
    if sys.platform != "win32":
        return []
    ids, used = (wintypes.DWORD * 8192)(), wintypes.DWORD()
    if not ctypes.WinDLL("psapi").EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(used)):
        return []
    found = {}
    for pid in ids[:used.value // ctypes.sizeof(wintypes.DWORD)]:
        path = process_path(pid)
        if path:
            found[key_of(path)] = path
    return list(found.values())


def is_running(path: str) -> bool:
    return key_of(path) in {key_of(item) for item in running_paths()}


def _start_menu() -> list:
    """(name, target) for every Start menu shortcut that points at a program."""
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; $s=New-Object -ComObject WScript.Shell; "
              "$f=@(\"$env:ProgramData\\Microsoft\\Windows\\Start Menu\",\"$env:APPDATA\\Microsoft\\Windows\\Start Menu\"); "
              "$r=@(Get-ChildItem $f -Recurse -Filter *.lnk -ErrorAction SilentlyContinue | ForEach-Object { "
              "$t=$s.CreateShortcut($_.FullName).TargetPath; if($t -like '*.exe'){[pscustomobject]@{n=$_.BaseName;p=$t}} }); "
              "ConvertTo-Json -Compress -InputObject $r")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, timeout=60, creationflags=NO_WINDOW).stdout
        return [(item["n"], item["p"]) for item in json.loads(out.decode("utf-8-sig") or "[]")]
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return []


def _app_paths() -> list:
    import winreg
    found = []
    base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, base) as root:
                for index in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, index)) as entry:
                            value = winreg.QueryValueEx(entry, "")[0]
                        found.append(("", os.path.expandvars(str(value).strip('"'))))
                    except OSError:
                        continue
        except OSError:
            continue
    return found


def _tools() -> list:
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    found = [("Command Prompt", str(system / "cmd.exe")), ("curl", str(system / "curl.exe"))]
    git = shutil.which("git")
    if git:
        found.append(("Git", git))
    return found


def make_entry(path: str, name: str = "", running=False) -> dict:
    stem = Path(path).stem
    return {"name": name or _description(path) or stem, "exe": Path(path).name, "path": path,
            "kind": classify(path), "running": running}


def discover() -> list:
    """Installed and running programs, supported ones first. Takes a few seconds."""
    if sys.platform != "win32":
        return []
    running = {key_of(path): path for path in running_paths()}
    windows = key_of(os.environ.get("SystemRoot", r"C:\Windows")) + os.sep
    found = {}
    for name, path in _start_menu() + _app_paths() + _tools() + [("", p) for p in running.values()]:
        key = key_of(path)
        file = os.path.basename(key)
        if key in found or not key.endswith(".exe") or any(word in file for word in IGNORED):
            continue
        if key.startswith(windows) and file not in TERMINALS:
            continue  # Windows' own components
        if not os.path.isfile(path):
            continue
        found[key] = make_entry(os.path.normpath(path), name, key in running)
    order = {"chromium": 0, "firefox": 0, "electron": 1, "manual": 2, "terminal": 3, "unsupported": 4}
    return sorted(found.values(), key=lambda a: (order.get(a["kind"], 5), a["name"].lower()))


# --- saved selection ----------------------------------------------------------

class Selection:
    """Chosen and manually added programs, kept in apps.json."""

    def __init__(self, path: Path):
        self.path = path
        data = common.load_json(path, {"selected": [], "custom": []})
        self.selected = [p for p in data["selected"] if isinstance(p, str)]
        self.custom = [p for p in data["custom"] if isinstance(p, str)]

    def save(self):
        common.save_json(self.path, {"selected": self.selected, "custom": self.custom})

    def is_selected(self, path: str) -> bool:
        return key_of(path) in map(key_of, self.selected)

    def set(self, path: str, on: bool):
        self.selected = [p for p in self.selected if key_of(p) != key_of(path)]
        if on:
            self.selected.append(path)
        self.save()

    def add_custom(self, path: str) -> str:
        path = validate_exe(path)
        if key_of(path) not in map(key_of, self.custom):
            self.custom.append(path)
        if SUPPORT[classify(path)][1]:
            self.set(path, True)
        self.save()
        return path

    def remove(self, path: str):
        self.custom = [p for p in self.custom if key_of(p) != key_of(path)]
        self.set(path, False)

    def merge(self, discovered: list) -> list:
        """Discovered programs plus saved ones that discovery did not find (or that vanished)."""
        known = {key_of(a["path"]) for a in discovered}
        extra = []
        for path in self.custom + self.selected:
            if key_of(path) not in known:
                known.add(key_of(path))
                extra.append(make_entry(path))
        return extra + discovered


# --- launching ----------------------------------------------------------------

def _environment() -> dict:
    # Variables belonging to this program (or a developer console) would confuse the child.
    drop = ("TCL_LIBRARY", "TK_LIBRARY", "ELECTRON_RUN_AS_NODE", "_MEIPASS2", "_PYI_APPLICATION_HOME_DIR",
            "_PYI_ARCHIVE_FILE", "_PYI_PARENT_PROCESS_LEVEL")
    return {k: v for k, v in os.environ.items() if k not in drop and not k.startswith("VSCODE_")}


def launch_plan(path: str, port: int, profiles: Path):
    """(arguments, extra environment) that start the program through 127.0.0.1:port."""
    kind = classify(path)
    proxy = f"127.0.0.1:{port}"
    flags = [f"--proxy-server=socks5://{proxy}", "--disable-quic",
             "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]
    if kind == "chromium":
        profile = profiles / Path(path).stem.lower()
        return [path, f"--user-data-dir={profile}", *flags, "--no-first-run", "--no-default-browser-check"], {}
    if kind == "electron":
        return [path, *flags], {}
    if kind == "firefox":
        profile = profiles / "firefox"
        profile.mkdir(parents=True, exist_ok=True)
        prefs = {"network.proxy.type": 1, "network.proxy.socks": "127.0.0.1", "network.proxy.socks_port": port,
                 "network.proxy.socks_version": 5, "network.proxy.socks_remote_dns": True,
                 "network.proxy.no_proxies_on": "", "network.http.http3.enable": False,
                 "media.peerconnection.ice.proxy_only": True, "network.trr.mode": 5}
        (profile / "user.js").write_text(
            "".join(f'user_pref("{k}", {json.dumps(v)});\n' for k, v in prefs.items()), encoding="utf-8")
        return [path, "-no-remote", "-profile", str(profile)], {}
    if kind == "terminal":
        url = f"socks5h://{proxy}"
        env = {"ALL_PROXY": url, "HTTPS_PROXY": url, "HTTP_PROXY": url}
        name = Path(path).name.lower()
        if name in ("curl.exe", "git.exe"):
            return [os.environ.get("ComSpec", "cmd.exe"), "/k",
                    f"echo {Path(path).stem} in this window uses the office connection."], env
        return [path], env
    if kind == "manual":
        return [path], {}
    raise ValueError(SUPPORT[kind][2])


def launch(path: str, port: int, profiles: Path) -> str:
    """Start the program through the tunnel. Returns what the user should know."""
    kind = classify(path)
    name = Path(path).name
    if kind == "electron" and is_running(path):
        raise ValueError(f"{name} is already running. Quit it completely (also from the tray), then launch it here.")
    args, extra = launch_plan(path, port, profiles)
    if kind == "manual" and is_running(path):
        return MANUAL[name.lower()].format(port=port)
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if kind == "terminal" else 0
    try:
        subprocess.Popen(args, env={**_environment(), **extra}, cwd=str(Path.home()), creationflags=flags,
                         close_fds=True)
    except OSError as exc:
        raise ValueError(f"Windows could not start {name}: {exc}") from exc
    if kind == "manual":
        return MANUAL[name.lower()].format(port=port)
    return f"Started {name} through the office."


# --- which program is using the proxy -------------------------------------------

def owner_of_connection(client_port: int, server_port: int) -> str:
    """Path of the program that opened the loopback connection client_port -> server_port."""
    if sys.platform != "win32":
        return ""

    class Row(ctypes.Structure):
        _fields_ = [("state", wintypes.DWORD), ("local_addr", wintypes.DWORD), ("local_port", wintypes.DWORD),
                    ("remote_addr", wintypes.DWORD), ("remote_port", wintypes.DWORD), ("pid", wintypes.DWORD)]

    def swap(value):  # ports are stored in network byte order
        return ((value & 0xFF) << 8) | ((value >> 8) & 0xFF)

    iphlp = ctypes.WinDLL("iphlpapi")
    size = wintypes.DWORD(0)
    iphlp.GetExtendedTcpTable(None, ctypes.byref(size), False, 2, 5, 0)
    for _ in range(3):
        buffer = ctypes.create_string_buffer(size.value + 4096)
        size = wintypes.DWORD(len(buffer))
        if iphlp.GetExtendedTcpTable(buffer, ctypes.byref(size), False, 2, 5, 0) == 0:
            break
    else:
        return ""
    count = wintypes.DWORD.from_buffer(buffer).value
    for row in (Row * count).from_buffer(buffer, ctypes.sizeof(wintypes.DWORD)):
        if swap(row.local_port) == client_port and swap(row.remote_port) == server_port:
            return process_path(row.pid)
    return ""


# --- icons --------------------------------------------------------------------

def icon_image(path: str):
    """The program's own icon as a Pillow image, or None."""
    if sys.platform != "win32":
        return None
    from PIL import Image

    class FileInfo(ctypes.Structure):
        _fields_ = [("icon", wintypes.HICON), ("index", ctypes.c_int), ("attributes", wintypes.DWORD),
                    ("display", wintypes.WCHAR * 260), ("type", wintypes.WCHAR * 80)]

    class IconInfo(ctypes.Structure):
        _fields_ = [("fIcon", wintypes.BOOL), ("x", wintypes.DWORD), ("y", wintypes.DWORD),
                    ("mask", wintypes.HBITMAP), ("color", wintypes.HBITMAP)]

    class Bitmap(ctypes.Structure):
        _fields_ = [("type", wintypes.LONG), ("width", wintypes.LONG), ("height", wintypes.LONG),
                    ("stride", wintypes.LONG), ("planes", wintypes.WORD), ("bits", wintypes.WORD),
                    ("data", ctypes.c_void_p)]

    class Header(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
                    ("planes", wintypes.WORD), ("bits", wintypes.WORD), ("compression", wintypes.DWORD),
                    ("image", wintypes.DWORD), ("xppm", wintypes.LONG), ("yppm", wintypes.LONG),
                    ("used", wintypes.DWORD), ("important", wintypes.DWORD)]

    shell32, user32, gdi32 = ctypes.WinDLL("shell32"), ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    user32.GetIconInfo.argtypes = [wintypes.HICON, ctypes.c_void_p]
    user32.DestroyIcon.argtypes = [wintypes.HICON]
    user32.GetDC.restype = wintypes.HDC
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    gdi32.GetObjectW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p]
    gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                                ctypes.c_void_p, wintypes.UINT]
    gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    info = FileInfo()
    if not shell32.SHGetFileInfoW(path, 0, ctypes.byref(info), ctypes.sizeof(info), 0x100) or not info.icon:
        return None
    parts = IconInfo()
    try:
        if not user32.GetIconInfo(info.icon, ctypes.byref(parts)) or not parts.color:
            return None
        bitmap = Bitmap()
        gdi32.GetObjectW(parts.color, ctypes.sizeof(bitmap), ctypes.byref(bitmap))
        width, height = bitmap.width, abs(bitmap.height)
        if not (0 < width <= 256 and 0 < height <= 256):
            return None
        header = Header(ctypes.sizeof(Header), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        pixels = ctypes.create_string_buffer(width * height * 4)
        screen = user32.GetDC(None)
        try:
            if not gdi32.GetDIBits(screen, parts.color, 0, height, pixels, ctypes.byref(header), 0):
                return None
        finally:
            user32.ReleaseDC(None, screen)
        image = Image.frombuffer("RGBA", (width, height), pixels.raw, "raw", "BGRA", 0, 1).copy()
        if image.getextrema()[3][1] == 0:  # old icons carry no transparency channel
            image.putalpha(255)
        return image
    finally:
        for handle in (parts.mask, parts.color):
            if handle:
                gdi32.DeleteObject(handle)
        user32.DestroyIcon(info.icon)
