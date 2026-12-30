# Connectivity, data use and life without Tailscale

The laptop needs some way to reach the office PC. A token, IP address or GPS position cannot carry packets
by itself; bytes always travel over the hotspot and then the internet.

## 1. Through Tailscale (default, proven)
Free for personal use within Tailscale's plan limits. Check with `tailscale ping 100.72.250.52`. On
30 Dec 2026 it replied **via DERP(bom)**, a relay in Mumbai, at 84-181 ms. A direct path would be faster.
To help Tailscale connect directly: allow UDP out on the office network, and enable UPnP/NAT-PMP or
forward UDP 41641 on the office router if you control it.

## 2. Direct, without Tailscale
Only the office end must be reachable; the laptop only dials out, so mobile carrier NAT does not matter.
Needs: a public IP on the office router (not carrier-grade NAT), a port forward of TCP 8765 to the office
PC, the office installed with `-AllowInternet`, and that public address (or a dynamic DNS name) entered
before creating the pairing code. The port is then visible to the whole internet. TLS, device keys and
failure rate limiting protect it, but this software has had no independent security audit. Do not do this
on a network you do not own.

The office public IP can change unless the provider gives a static one.

## 3. Relay server (not built)
If the office has no reachable address, both ends would dial a small rented server that joins the
connections. Expect a monthly fee for the server (usually a few US dollars) plus bandwidth; every byte
goes in and out of it, so check how the host counts transfer. Tailscale's relays already do this job for
free today, which is why it was not built. NAT hole punching is likewise left to Tailscale.

## Data use
OfficeLink cannot make mobile data free or smaller. TLS framing, plus Tailscale's own encryption, add
roughly 5-10% (an estimate, not measured). The app counts payload bytes only; Windows Settings > Network >
Data usage shows what the hotspot really used.

To actually use less data, work on the office PC by **remote desktop** (screen changes are sent, downloads
stay at the office). Video-heavy work may use more that way, so measure both.
