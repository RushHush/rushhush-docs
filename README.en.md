# RushHush Docs

[简体中文](./README.md) · **English**

**RushHush** is a cross-platform, self-hosted voice chat system supporting dual-mode media transport: **Server Relay (embedded Pion WebRTC audio SFU)** and **Direct P2P (Opus-over-EasyTier)**.

This repository is the **Single Source of Truth (SSOT)** for architecture design and cross-platform protocol specifications across all clients and the server.

## Why "RushHush"?

> **Rush for latency, Hush for noise & privacy.**

- **Rush**: Represents low-latency real-time voice communication and gaming sessions—driven by native Opus encoding and EasyTier user-space P2P direct connections (plus on-demand TUN virtual LAN).
- **Hush**: Represents clean speech and zero-cloud self-hosted privacy—filtering ambient noise via on-device AI noise suppression (DeepFilterNet3 / RNNoise) while hiding public IP addresses through `privacyRelayOnly` and per-room network isolation.

## Repository Map

| Repository | Tech Stack | Responsibility |
| :--- | :--- | :--- |
| `rushhush-docs` | Markdown / OpenAPI 3.1 / YAML | Architecture design, REST / WS / MeshTicket protocol contracts, deployment & troubleshooting docs |
| `rushhush-server` | Go 1.25 + embedded Pion WebRTC SFU + Supervisor + SQLite + `certmagic` | Control-plane API, WS signaling, embedded pure-Go audio SFU, MeshTicket issuing, embedded Web bundle, and `easytier-core` supervision |
| `rushhush-web` | React + TypeScript + Vite + native WebRTC | Web / PWA client (zero third-party RTC SDKs, primarily Server SFU) |
| `rushhush-desktop` | Rust + `iced` 0.14 + `cpal` + `easytier-core` Sidecar | Native Win / macOS / Linux desktop client with bundled `easytier-core` sidecar, DeepFilterNet3 / RNNoise, native Opus P2P, and Game LAN TUN |
| `rushhush-mobile` | Flutter (Dart + FFI) | iOS / Android client with native WebRTC, Opus P2P dynamic library, and background keep-alive / CallKit |

## Documentation Index

### Architecture
- [architecture/overview.md](./architecture/overview.md) — v2.2 overall architecture, embedded Pion SFU, dual-transport state machine, and LGPL-3.0 compliance strategy

### UI Design (`design/`)
- [design/ui-spec.md](./design/ui-spec.md) — Visual tokens, dual-ring avatars, 3-part voice dock, modals, independent mute/deafen, admin channel config, and member context menu specs
- [design/rushhush-ui.pen](./design/rushhush-ui.pen) — Cross-platform UI designs (Server / Web / Desktop / Mobile, 33 artboards)

### Cross-Platform Protocol Specs (`specs/`)
- [specs/openapi.yaml](./specs/openapi.yaml) — REST API contract (OpenAPI 3.1, `/api/v1` prefix)
- [specs/ws-events.md](./specs/ws-events.md) — WebSocket signaling envelope, auth, heartbeat, snapshot recovery, and all event definitions
- [specs/mesh-ticket.md](./specs/mesh-ticket.md) — EasyTier dynamic mesh ticket (`MeshTicket`), key rotation, and native Opus-over-EasyTier frame format
- [specs/error-codes.md](./specs/error-codes.md) — Unified error codes across REST / WS / client transport layers

### Deployment & Compliance (`deploy/`)
- [deploy/config.example.yaml](./deploy/config.example.yaml) — Configuration template for the Docker-free release package
- [deploy/self-host-guide.md](./deploy/self-host-guide.md) — Extract-and-run self-hosting guide, port/NAT checklist, `doctor` diagnostics, and system service setup
- [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md) — Third-party open-source license notices (including EasyTier LGPL-3.0 and Pion WebRTC MIT)

## Cross-Platform Conventions

1. **Naming Conventions**:
   - REST JSON & WebSocket payloads: `camelCase`.
   - YAML config & SQL columns: `snake_case`.
2. **Resource ID Prefixes** (ULID):
   - User `u_`, Channel `ch_`, Message `msg_`, Attachment `att_`, Invite `inv_`, Session `sess_`, Audit Log `aud_`.
3. **Transport Mode Enums**:
   - Channel policy `transportMode`: `auto` | `server` | `p2p`
   - Active runtime path `activeTransport`: `sfu` | `p2p_direct` | `p2p_relayed`
   - Local privacy option: `privacyRelayOnly` (`boolean`, forces SFU / relay to hide public IP)
4. **Role Enums**: `owner` | `admin` | `moderator` | `member` | `guest`
