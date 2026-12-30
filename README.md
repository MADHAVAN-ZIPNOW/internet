# OfficeLink OLT 1.0.2

Use the office PC's internet connection from the village laptop through an encrypted tunnel.
Windows 10/11, 64-bit. The installed programs need no Python.

## Quick start

**Office PC** (`desktop-3g4fbj3`)
1. Extract the whole ZIP. Double-click `INSTALL_OFFICE.bat` and approve the administrator prompt.
2. Open **OfficeLink Office**. It starts the gateway by itself.
3. **Pairing** > **Create pairing code** > **Copy** (not needed if already paired).
4. Send the code to the laptop privately (it is a password).

**Village laptop** (`desktop-jdifo6b`)
1. Extract the ZIP. Double-click `INSTALL_VILLAGE.bat`.
2. **Turn the Tailscale exit node off** (tray icon > Exit node > None). Keep Tailscale connected.
3. Open **OfficeLink Village** > **Pairing** > paste the code > **Save**.
4. **Applications** > tick programs > **Launch selected**.
5. Full Tunnel (all traffic) is on **Connection Mode**; test apps first.

OfficeLink restores the network on Disconnect, after an app crash, and at the next start-up or sign-in after a
restart. If internet ever stays broken, double-click `RESTORE_NETWORK.bat`.

**Upgrading:** disconnect, close the apps, then install 1.0.2 over the old version. In 1.0 and 1.0.1,
whole-computer mode could not start (wrong `tun2socks` options).

**Testing on your two PCs:** follow [Documentation/TWO_PC_TEST.md](Documentation/TWO_PC_TEST.md).

## What is finished
Read [Documentation/TEST_REPORT.md](Documentation/TEST_REPORT.md). Selected Applications works between the two
PCs with Edge, Chrome and curl. **Full Tunnel has not been run on real computers.** Arbitrary programs cannot be
routed one by one: see [APPLICATION_SELECTION.md](Documentation/APPLICATION_SELECTION.md).

## Limits
- All tunnel traffic still uses the laptop's mobile hotspot. OfficeLink does **not** save mobile data;
  encryption overhead makes usage slightly higher.
- Ping (ICMP) does not pass through. TCP and UDP do. Public IPv6 is blocked while connected.
- QUIC (UDP 443) is dropped on purpose so browsers use TCP.
- The office PC must stay powered on, signed in and online.
- One program at each end: this is a personal tool, not an audited VPN product.

## Contents
| Folder | What |
|---|---|
| `Release/` | Ready-built Windows programs |
| `Office_PC/`, `Village_PC/` | Desktop app source |
| `Core/` | Tunnel, gateway, security and routing code |
| `Network/` | Route and rollback scripts, Wintun, tun2socks |
| `Security/` | Security design and limits |
| `Installer/` | Install, uninstall, rebuild |
| `Tests/` | Automated tests |
| `Documentation/` | Install, architecture, connectivity, troubleshooting, testing |

## Earlier versions
- **v0.1** was a plain TCP echo test with a shared token sent without encryption of its own. It proved the
  path works; none of it forwards internet traffic. Replaced.
- **v0.2** was never validated and its files were not available, so 1.0 was written fresh from its
  feature list (TLS, shared secret, certificate fingerprint, Tkinter apps, SOCKS5, counters).
