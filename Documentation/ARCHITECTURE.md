# Architecture

```
VILLAGE LAPTOP                                            OFFICE PC
apps ──> Windows routes ──> Wintun adapter
                              │
                           tun2socks ──> SOCKS5 127.0.0.1:1080
(apps-only mode skips to here) ──────────────┘   │
                                          OfficeLink client
                                                 │  TLS 1.3 over TCP, pinned certificate
                                                 │  (inside Tailscale today)
                                                 └──────────────> OfficeLink gateway ──> internet
```

## Why the office needs no NAT
tun2socks rebuilds TCP and UDP connections from the captured packets. The office app then makes ordinary
socket connections, so replies come back to it naturally. No IP forwarding, Windows NAT, Internet
Connection Sharing or office-side adapter is involved, so nothing on the office network setup changes.
The cost: only TCP and UDP are carried (no ping or other IP protocols).

## Tunnel
- One TLS connection per TCP connection or UDP socket, so a slow download cannot stall the others.
- Four authenticated spare connections are kept ready to hide the handshake delay.
- A control connection pings every 3 seconds (latency, office IP, sharing state) and drives reconnection
  with 1, 2, 4, 8, 15 second back-off.
- UDP (DNS, games, calls) is carried inside TCP. It works, but real-time audio and video can stutter on a
  poor link.
- No compression: web traffic is already compressed and encrypted, so it would cost CPU and save nothing.

## Full-system routing order
1. Check administrator rights, files and that no Tailscale exit node is active.
2. Connect, authenticate and fetch a public IP **through the tunnel**. Stop here on any failure.
3. Start tun2socks, then `route_up.ps1`. Before any change it saves the adapter's address, DNS, DHCP and
   metric plus the exact items it is about to create to `%ProgramData%\OfficeLink\state.json`, registers the
   recovery task and starts the crash watcher. Then: address, metric, DNS, routes, DNS policy rule, IPv6 block.
4. Fetch the public IP normally. If it is not the office address, or the office is unreachable, roll back.

## Recovery
`route_down.ps1` is the only code that undoes changes. It can run any number of times.

| Event | What runs it |
|---|---|
| Disconnect, window closed, failed connection | the app |
| Any step of `route_up.ps1` fails | `route_up.ps1` itself |
| tun2socks stops | the app |
| App crashes or is ended | `route_watch.ps1`, a hidden helper |
| Restart or power cut | task "OfficeLink Network Recovery" (SYSTEM, at start-up and sign-in) |
| Anything else | `RESTORE_NETWORK.bat` |

It removes only what `state.json` lists: each DNS rule and firewall rule carries a per-session ID, and a
route that already existed is never recorded. If a step fails it reports it, keeps the state and the task,
and a new connection is refused until the restore succeeds. The state folder is writable by administrators
only. The existing default route is never changed, and new routes live in memory only.

While connected and the office is unreachable, internet is paused rather than silently falling back to the
hotspot.

## Later
The protocol is small (`Core/officelink/protocol.py`): a JavaFX front end or Java client can reuse it.
