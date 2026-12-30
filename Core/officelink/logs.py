"""Read, classify and export the program logs. Secrets are removed on the way in and out."""
import logging
import re
from pathlib import Path

_SECRETS = (
    (re.compile(r"OLT1-[A-Za-z0-9_\-=]+"), "OLT1-[hidden]"),
    (re.compile(r"\b[0-9a-fA-F]{64}\b"), "[hidden]"),
    (re.compile(r"(?i)(\"?(?:key|mac|password|secret)\"?\s*[:=]\s*)[^\s,}]+"), r"\1[hidden]"),
)

CATEGORIES = ("All", "Connection", "Authentication", "Routing", "Recovery", "Errors")


def redact(text: str) -> str:
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    return text


class RedactFilter(logging.Filter):
    def filter(self, record):
        record.msg, record.args = redact(record.getMessage()), ()
        return True


def category(level: str, message: str) -> str:
    text = message.lower()
    if any(word in text for word in ("authentication", "rejected", "pairing", "security check", "device added",
                                     "device removed")):
        return "Authentication"
    if any(word in text for word in ("recover", "restore", "rollback", "route_down", "leftover")):
        return "Recovery"
    if any(word in text for word in ("rout", "tun2socks", "adapter", "wintun")):
        return "Routing"
    if level in ("WARNING", "ERROR", "CRITICAL"):
        return "Errors"
    return "Connection"


def read(folder: Path, limit: int = 2000) -> list:
    """Newest first: (time, level, category, message)."""
    lines = []
    for name in ("officelink.log.3", "officelink.log.2", "officelink.log.1", "officelink.log"):
        try:
            lines += (folder / name).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
    entries = []
    for line in lines[-limit:]:
        match = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ (\w+) (.*)", line)
        if match:
            when, level, message = match.groups()
            entries.append((when, level, category(level, message), redact(message)))
        elif entries and line.strip():  # continuation of a traceback
            when, level, group, message = entries[-1]
            entries[-1] = (when, level, group, f"{message} | {redact(line.strip())}"[:600])
    return entries[::-1]


def search(entries: list, text: str = "", group: str = "All") -> list:
    needle = text.strip().lower()
    return [e for e in entries
            if (group == "All" or e[2] == group or (group == "Errors" and e[1] in ("WARNING", "ERROR")))
            and (not needle or needle in " ".join(e).lower())]


def export(entries: list, target: Path) -> None:
    target.write_text("".join(f"{t}  {level:<7} {group:<14} {redact(m)}\n" for t, level, group, m in entries),
                      encoding="utf-8")
