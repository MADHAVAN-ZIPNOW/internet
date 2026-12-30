# Network and security audit (1.0.2)

Method: code review, automated tests, and a live apps-only run between the two PCs. Not a third-party audit.

| Area | Finding | Status |
|---|---|---|
| TLS | TLS 1.3 minimum, both sides | Tested |
| Certificate pinning | SHA-256 fingerprint checked before anything is sent; wrong one refused | Tested |
| Authentication | per-device 256-bit key, HMAC-SHA256 over a fresh nonce, constant-time compare, 10 failures/min/address | Tested (rate limit by review) |
| Pairing | code contains the key; stored with DPAPI; a saved code file is plain text | Delete code files after use |
| Revocation | removing a device drops it and rejects its key | Tested |
| TCP / UDP forwarding | office resolves names; loopback, link-local, multicast and (by default) LAN blocked | Tested |
| SOCKS5 | listens on 127.0.0.1 only; no password | Other local programs can use it while connected |
| Connection pool | 4 spares, dropped after 60 s, below the office's 90 s idle limit | Review |
| DNS, apps mode | browsers and curl (`socks5h`) resolve at the office | Review; leak site NOT TESTED |
| DNS, Full Tunnel | NRPT rule for all names to the chosen resolvers | Simulated only |
| IPv6 | Full Tunnel blocks public IPv6; proxy refuses IPv6 targets | Simulated only |
| Routing loop to office | host route to the office address is added before the /1 routes when needed | Simulated only |
| Routing loop, Tailscale | **open risk**: Full Tunnel relies on Tailscale binding its own packets to the physical adapter, so they are not captured by the /1 routes | NOT TESTED |
| Rollback and crash/reboot recovery | journal written first, watcher, SYSTEM start-up task, repeatable restore | Simulated only |
| Shutdown | closing either program disconnects cleanly | Tested on the village logic |
| Logs | keys and pairing codes removed by a filter on writing and on display/export | Tested |
| Office private key | `gateway.key` is unencrypted in the user's profile | Anyone with that account can read it |

## Full Tunnel check for the open risk
While Full Tunnel is connected run `tailscale ping desktop-3g4fbj3`. It must answer and the OfficeLink
dashboard must stay Connected for several minutes. If not: Disconnect, or run Restore Network.
