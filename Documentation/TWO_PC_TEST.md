# Two-PC test: what needs you at the computers

Do the steps in order and stop at the first FAIL. Reports are saved in `OfficeLink-reports` on each
desktop. They contain public IP addresses and network settings, but no keys or pairing codes.

Tailscale stays connected on both PCs the whole time: it is how OfficeLink reaches the office and how you
manage it. Only the **exit node** is turned off.

## A. Office PC (in person or by Remote Desktop)
| Step | Do | Pass when |
|---|---|---|
| A1 | Extract the ZIP, run `INSTALL_OFFICE.bat` | "OfficeLink Office installed" |
| A2 | Power settings: Sleep **Never** when plugged in | |
| A3 | Open OfficeLink Office | Dashboard shows "Running" |
| A4 | Run `CHECK_OFFICE.bat` | 0 failed. Note the **office public IP** |
| A5 | New laptop only: Pairing > Create pairing code > Copy; send it privately | |

The office app starts when someone signs in. After a restart of the office PC (for example Windows
Update), it is not running until a sign-in.

## B. Village laptop, apps only (no network settings change)
| Step | Do | Pass when |
|---|---|---|
| B1 | Run `INSTALL_VILLAGE.bat` | Shortcuts "OfficeLink Village" and "OfficeLink Restore Network" |
| B2 | Tailscale tray icon > Exit node > **None** | |
| B3 | `CHECK_VILLAGE.bat` > 1 Before | 0 failed |
| B4 | OfficeLink Village > Pairing (paste and Save if not paired), Connection Mode A, Connect | "Connected" |
| B5 | `CHECK_VILLAGE.bat` > 2 Apps | 0 failed. **This confirms office internet routing** |
| B6 | Applications: tick Edge or Chrome > Launch selected, open `api.ipify.org`; turn the hotspot off for 30 s, then on | Office IP; Status "Using office"; returns to Connected |
| B7 | Disconnect, `CHECK_VILLAGE.bat` > 4 After | 0 failed |

## C. Village laptop, whole computer (only after B passes)
Keep the hotspot working and the ZIP folder open. If anything goes wrong, run **OfficeLink Restore
Network** on the desktop, then `CHECK_VILLAGE.bat` > 4.

| Step | Do | Pass when |
|---|---|---|
| C1 | Connection Mode B > Connect > approve the restart > Connect | "All traffic goes through the office" |
| C1b | `tailscale ping desktop-3g4fbj3`, and wait 3 minutes | It answers; still Connected (see NETWORK_AUDIT.md) |
| C2 | `CHECK_VILLAGE.bat` > 3 Whole, then dnsleaktest.com | 0 failed; no mobile-provider DNS servers |
| C3 | Disconnect, then check 4 After | 0 failed |
| C4 | Connect again, then check 5 Crash | 0 failed |
| C5 | Connect again, restart the laptop, sign in, wait 1 minute, check 4 After | 0 failed |
| C6 | Connect again, hold the power button, start again, check 4 After | 0 failed |
| C7 | On the office, untick "Share internet" while connected | Village shows "office sharing is OFF" and no traffic leaves by the hotspot |

## If something fails
Send the report files plus `%APPDATA%\OfficeLink\village\officelink.log` and `tun2socks.log`.
