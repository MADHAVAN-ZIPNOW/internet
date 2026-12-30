# Selected Applications mode

## Why it was missing
1.0.2 before this update only started a SOCKS5 proxy on `127.0.0.1:1080` and offered one "Open browser" button.
There was no list, selection, storage or launcher.

## How routing works
Windows has no built-in per-program proxy. OfficeLink therefore **launches** a selected program already
configured to use its local SOCKS5 server, which forwards through the TLS tunnel to the office. Nothing in
Windows is changed, and every program not launched this way keeps the normal connection.

| Support | Programs | How |
|---|---|---|
| Full | Chrome, Edge, Brave, Vivaldi, Opera, Chromium | separate OfficeLink profile, `--proxy-server`, QUIC and non-proxied WebRTC off |
| Full | Firefox | separate profile with SOCKS5 and remote DNS preferences |
| Partial | Electron apps (VS Code and others) | `--proxy-server`; must be closed first; background Node code may go direct |
| Tools | curl, git, Command Prompt, PowerShell | proxy environment variables; only programs that read them |
| Manual | Telegram | enter SOCKS5 `127.0.0.1:1080` inside the app |
| No | everything else, including Microsoft Store apps such as WhatsApp | use Full Tunnel |

## Rules to know
- A program must be started from OfficeLink (**Launch selected**). A window you opened yourself stays direct.
- Separate browser profiles start without your bookmarks or logins; they keep their own afterwards.
- On Disconnect, launched programs lose their connection. They do not fall back to the hotspot.
- While connected, any program on this PC could use the local proxy if configured to; other PCs cannot.
- The Status column says **Using office (n)** only after OfficeLink has seen that program's own connections
  (matched by process).

## Not implemented
Forcing an arbitrary `.exe` through the tunnel. It needs packet interception per process (for example a
WinDivert based redirector, or full capture plus a per-process decision), a driver-level change that needs
administrator rights and its own testing.

## Discovery and storage
Programs come from Start menu shortcuts, the registry "App Paths", running processes and a few command line
tools. Add others by path or **Browse**. Selection is saved in `%APPDATA%\OfficeLink\village\apps.json`.
An app that moves to a new folder after its update shows as **Missing**; remove and tick it again.
