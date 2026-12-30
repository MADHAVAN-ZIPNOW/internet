# OfficeLink OLT 1.0.2 installation guide

## Before you start
- Both PCs: Windows 10/11 64-bit, Tailscale signed in to the same account.
- Someone must be able to work on the office PC (in person or Remote Desktop).
- To send the ZIP from the laptop with Taildrop:
  `tailscale file cp OfficeLink_OLT_1.0.2_COMPLETE.zip desktop-3g4fbj3:`
- The programs are not code-signed. SmartScreen may warn: **More info > Run anyway**.
- No Python is needed on either PC.

## Upgrading from an earlier OfficeLink
Disconnect, then close **both** OfficeLink programs before running the installer (it refuses while they run).
Pairing, devices and settings are kept in `%APPDATA%\OfficeLink`, so you do not need to pair again.

## Office PC
1. Right-click the ZIP > Properties > tick **Unblock** (if shown) > extract.
2. Run `INSTALL_OFFICE.bat`. It copies the program to `C:\Program Files\OfficeLink OLT`, creates shortcuts,
   opens it at sign-in and allows TCP 8765 from Tailscale addresses (`100.64.0.0/10`) only.
3. Settings > System > Power: **Sleep: Never** when plugged in.
4. Open **OfficeLink Office** > **Pairing** > name the device > **Create pairing code** > **Copy**.
   A new device is only needed for a new laptop.

The office app runs as your normal user. After a restart of the office PC it starts at the next sign-in.

Another port: `powershell -ExecutionPolicy Bypass -File Installer\install.ps1 -Role Office -Port 9000`, and set
the same port on the Configuration page.

## Village laptop
1. Extract the ZIP, run `INSTALL_VILLAGE.bat`.
2. Tailscale tray icon > **Exit node > None**. Keep Tailscale connected.
3. Open **OfficeLink Village** > **Pairing** > paste the code > **Save** > **Test Connection**.
4. **Applications**: tick programs, then **Launch selected** (it offers to connect first).

`wintun.dll` and `tun2socks.exe` are inside the program; nothing else to install.

## Recovery
Full Tunnel changes are undone on Disconnect, after a crash, and at the next start-up or sign-in. If internet
stays broken: **OfficeLink Restore Network** on the desktop, `RESTORE_NETWORK.bat`, or Settings > **Restore
network now**.

## Uninstall
`UNINSTALL.bat`. Settings and keys stay; run `Installer\uninstall.ps1 -RemoveSettings` to delete them too.

## Build it yourself
Python 3.10+, then `powershell -ExecutionPolicy Bypass -File Installer\build.ps1`. It runs the tests, builds
both programs and writes `dist\OfficeLink_OLT_1.0.2_COMPLETE.zip`.
