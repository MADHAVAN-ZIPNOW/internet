# Test report, 2026-12-30

## Automated tests (one PC)
53 tests pass: tunnel over real TLS (TCP, UDP, authentication, pinning, reconnect, blocking), application
classification, selection storage, invalid paths, launch commands, per-program attribution, log redaction,
full-tunnel preflight, DNS option, every screen and control of both programs, installer in a sandbox, and
route/DNS/IPv6 rollback and crash/reboot recovery **against a simulated Windows network**.

## Live test between the two PCs (apps-only)
Village laptop on hotspot (exit node off) to `100.72.250.52:8765`, using the existing pairing and a temporary
second tunnel run from source. The office PC was running the **previous** office build.

| Request | Public IP seen |
|---|---|
| Edge, launched with OfficeLink's options (headless) | 115.99.48.91 (office) |
| Chrome, same (headless) | 115.99.48.91 (office) |
| curl with proxy variables | 115.99.48.91 (office) |
| curl without them | 106.192.175.247 (village) |

2,000,000 bytes downloaded through the office at about 1.15 MB/s; latency 78 ms.

## Feature status
| Feature | Result | Note |
|---|---|---|
| Multi-screen village app | PASS | screens captured, handlers tested |
| Multi-screen office app | PASS | on the laptop; not yet run on the office PC |
| Application discovery and icons | PASS | 67 programs found on the laptop |
| Multi-selection, search, custom path, saving | PASS | |
| Selected routing: Edge, Chrome | PASS | two PCs, headless windows |
| Selected routing: curl, git | PASS | git on one PC |
| Unselected program stays direct | PASS | two PCs |
| Selected routing: Firefox | NOT TESTED | not installed |
| Selected routing: VS Code / Electron | NOT TESTED | it was in use |
| Selected routing: Telegram manual | NOT TESTED | |
| Selected routing: any arbitrary program | FAIL | not implemented, see APPLICATION_SELECTION.md |
| Visible browser window opened by Launch selected | NOT TESTED | same options, headless only |
| Gateway, authenticated tunnel | PASS | two PCs |
| Packaged office window; packaged village to packaged gateway (command line) | PASS | one PC |
| Packaged village window | NOT TESTED | an installed copy was open on the laptop |
| Pairing, revoke, Test Connection | PASS | one PC |
| Real-time status, speeds, traffic chart | PASS | |
| Reconnect after real hotspot loss | NOT TESTED | gateway restart passes |
| Diagnostics, logs, export | PASS | |
| Full Tunnel on real Windows | NOT TESTED | no route was changed on either PC |
| Rollback, DNS, IPv6, crash, reboot on real Windows | NOT TESTED | simulated: pass |
| New installers with administrator rights | NOT TESTED | sandbox: pass |
| Start with Windows, sleep prevention | NOT TESTED | |

Steps for the NOT TESTED items: TWO_PC_TEST.md.
