# Troubleshooting

Logs: `%APPDATA%\OfficeLink\office\officelink.log` and `...\village\officelink.log`, `tun2socks.log`.

| Problem | What to do |
|---|---|
| Internet broken after using OfficeLink | Wait 15 s, then run `RESTORE_NETWORK.bat`. |
| "An earlier session has not been restored" | Run `RESTORE_NETWORK.bat` and read what it reports. |
| "Cannot reach the office" | Office app running? `tailscale ping 100.72.250.52`. Then `Test-NetConnection 100.72.250.52 -Port 8765`. |
| "Office rejected this device" | The device was removed or the office settings reset. Make a new pairing code. |
| "Security check failed" | The office certificate changed (reinstalled with settings deleted). Pair again. If you did not reinstall, do not connect. |
| "Turn off the Tailscale exit node" | Tray icon > Exit node > None, or `tailscale set --exit-node=` |
| Port 8765 in use on the office | The old v0.1 gateway may still be running; close it. |
| Port 1080 in use on the laptop | Change `socks_port` in `%APPDATA%\OfficeLink\village\settings.json`. |
| Routing rolled back | Read the message and `tun2socks.log`. Antivirus may block `tun2socks.exe`. Apps-only mode still works. |
| Slow | Check `tailscale ping`: "via DERP" means relayed. |
| Ping fails but web works | Expected: ping is not carried. |
| Disconnects overnight | The office PC slept, restarted or nobody is signed in. |
