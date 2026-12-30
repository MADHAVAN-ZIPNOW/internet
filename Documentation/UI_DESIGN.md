# Interface design

Both programs share one shell (`Core/officelink/ui.py`): navigation on the left, one page on the right.
Built with CustomTkinter (MIT) on Tkinter.

| Choice | Value |
|---|---|
| Themes | dark (default), light, system |
| Accent | blue `#4F7CFF`; green = working, amber = attention, red = failed, grey = not tested |
| Type | Segoe UI; icons from Segoe MDL2 Assets (part of Windows) |
| Shapes | rounded cards (14 px) and buttons (9 px) |
| Motion | status dot pulses while connecting or reconnecting |
| Layout | long lists use pages with Previous / Next instead of scrolling |
| Refresh | visible page once a second; Tailscale state and public IP every 30 s |

## Village screens
Dashboard, Connection Mode, Applications, Pairing, Diagnostics, Settings, Logs, About.

## Office screens
Dashboard, Connected Devices, Pairing, Traffic, Configuration, Diagnostics, Security Logs, Settings, About.

## Rules for the numbers
Every figure is measured by the program or shown as "-". Speeds are byte counters divided by elapsed time;
latency is the round trip of the control ping (every 3 s). Diagnostics say NOT TESTED when a check cannot be
made in the current state.

## Code
`Village_PC/village_app.py` and `Office_PC/office_app.py` hold the logic and command line;
`village_ui.py` and `office_ui.py` hold the screens.
