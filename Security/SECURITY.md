# Security

## Protections
- TLS 1.3 (OpenSSL). The office certificate is pinned by SHA-256 fingerprint; the laptop sends nothing
  until it matches.
- Each device has its own random 256-bit key, proven by HMAC-SHA256 over a fresh nonce. Remove a device to
  revoke it at once.
- Ten failed logins per minute per address triggers a block. Handshakes time out; message sizes are capped.
- Village devices cannot reach the office PC itself or its local network unless "Also allow office network
  devices" is ticked. Names are resolved at the office and the resolved address is checked.
- Device keys and the pairing code are stored with Windows DPAPI (current user).
- The local proxy listens on 127.0.0.1 only. No secrets are built into the programs.

## Know these limits
- The office private key (`gateway.key`) is a plain file in the office user's profile.
- Any program running on the laptop can use the local proxy while connected.
- A pairing code is a password. Send it privately and remove unused devices.
- The programs are not code-signed and the protocol has not been independently audited.
- The third-party parts are [tun2socks](https://github.com/xjasonlyu/tun2socks) 2.7.0 (MIT) and
  [Wintun](https://www.wintun.net) 0.14.1 (its own licence, in `Network/vendor`).

## Permission
Everything you browse leaves from the office connection and is visible to that network as its traffic.
If the office PC or line belongs to an employer, get their approval first; unapproved tunnels often break
IT policy.
