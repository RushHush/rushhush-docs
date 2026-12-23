# RushHush Docs

[简体中文](./README.md) · **English**

**RushHush** is a cross-platform, self-hosted voice chat system featuring dual-mode transport: **Server Relay (embedded Pion WebRTC audio SFU)** and **EasyTier Direct P2P**.

This repository is the **Single Source of Truth** for architecture design, cross-client protocol contracts, and UI specifications across all RushHush repositories.

## Why "RushHush"?

> **Rush for latency, Hush for noise & privacy.**

- **Rush**: Ultra-low-latency voice and squad gaming powered by native 4-tier Opus (`32k / 64k / 96k / 128k`) and userspace EasyTier P2P direct paths (plus opt-in TUN Game LAN).
- **Hush**: Clean human voice and self-hosted privacy via on-device AI noise suppression (DeepFilterNet3 / RNNoise), `privacyRelayOnly` relay enforcement, private room isolation, and zero mandatory cloud dependencies.

## Ecosystem Map

| Repository | Tech Stack | Responsibility |
| :--- | :--- | :--- |
| [`rushhush-docs`](https://github.com/RushHush/rushhush-docs) | Markdown / OpenAPI 3.1 / YAML / Pencil | Architecture, REST / WS / MeshTicket / Storage / Plugin specs, UI design files, and deployment guides |
| [`rushhush-server`](https://github.com/RushHush/rushhush-server) | Go 1.25 + embedded Pion WebRTC v4 SFU + SQLite + `certmagic` | Single-binary self-hosted server: REST API, WS signaling, audio SFU, multi-backend blob storage, capability negotiation, embedded Web UI, EasyTier Supervisor |
| [`rushhush-web`](https://github.com/RushHush/rushhush-web) | React 19 + TypeScript + Vite + Zustand + RNNoise WASM | Web / PWA client and `/admin` console (embedded into `rushhush-server` by default) |
| [`rushhush-desktop`](https://github.com/RushHush/rushhush-desktop) | Pure Rust `iced 0.14` + `cpal 0.18` + DeepFilterNet3 / RNNoise | Zero-WebView native multi-window desktop client: transparent click-through game overlay, V1 out-of-process Sidecar plugin host, standalone `rushhush-plugin-easytier` dual-session plugin, channel-synced EasyTier config page |
| [`rushhush-mobile`](https://github.com/RushHush/rushhush-mobile) | Flutter (Dart) + EasyTier FFI interface | iOS / Android client (multi-instance, voice & chat, Game LAN, LGPL-3.0 dynamic-library interface) |
| [`rushhush-website`](https://github.com/RushHush/rushhush-website) | Vue 3 + TypeScript + Vite | Official website deployed to [GitHub Pages](https://rushhush.github.io/rushhush-website/) |

## Document Index

### Architecture (`architecture/`)
- [architecture/overview.md](./architecture/overview.md) — System overview, embedded Pion SFU, dual-transport state machine, Desktop out-of-process Sidecar plugin host, and LGPL-3.0 isolation policy

### UI & Interaction Design (`design/`)
- [design/ui-spec.md](./design/ui-spec.md) — Graphite palette tokens, dual-ring speaking avatars, 3-segment VoiceDock, hover popovers, independent mute/deafen, admin channel settings, member context menu, storage & attachments UI, transparent game overlay (locked/unlocked + `OverlayBadge`), Plugins Management, and **EasyTier Detailed Config (7.4)**
- [design/rushhush-ui.pen](./design/rushhush-ui.pen) — Visual design boards for Server / Web / Desktop / Mobile (including Plugins Management & Extension Slots, EasyTier Config Page, and In-Game Overlay)

### Cross-Platform Specifications (`specs/`)
- [specs/openapi.yaml](./specs/openapi.yaml) — REST API contract (OpenAPI 3.1, `/api/v1` prefix, including `ServerInfo.capabilities` and `join.capabilities.features`)
- [specs/ws-events.md](./specs/ws-events.md) — WebSocket signaling envelope, `auth.hello`, runtime `session.capabilities_update`, heartbeat, snapshot recovery, and event catalog
- [specs/mesh-ticket.md](./specs/mesh-ticket.md) — EasyTier dynamic `MeshTicket`, secret rotation, and native Opus-over-EasyTier framing
- [specs/storage-and-attachments.md](./specs/storage-and-attachments.md) — Multi-backend object storage (`local` / `aliyun_oss` / `s3`), presigned direct/proxy uploads, thumbnails, and orphan cleanup
- [specs/plugin-architecture.md](./specs/plugin-architecture.md) — V1 plugin architecture spec & V2 roadmap (hardened OS IPC, 9-byte framing, bidirectional EOF cleanup, 120-line log ring buffer, dual-session EasyTier, `mesh.config.*` RPCs, and capability negotiation)
- [specs/plugin-v2-server-desktop.md](./specs/plugin-v2-server-desktop.md) — **[Draft · Priority]** V2 plugin architecture focused on Server & Desktop (`wasmtime`/`wazero`, standalone `wry` custom UI window, `.rhplugin` + `Ed25519`, `roomPlugins`)
- [specs/plugin-package-and-registry.md](./specs/plugin-package-and-registry.md) — **[Frozen · Phase 2A]** `.rhplugin` package format, `manifest.json` v2 / `hashes.json` / `signature.json` / `index.json` JSON Schemas ([`specs/schemas/`](./specs/schemas/)), canonical-JSON `Ed25519` signing and verification flow, V1 compatibility mapping, and the official `rushhush-plugins` registry layout and publish checks
- [specs/plugin-bridge-sdk.md](./specs/plugin-bridge-sdk.md) — **[Frozen · Phase 2B]** `RushHushPluginBridge` JS SDK (`postMessage` envelope, method/event catalog mapped 1:1 to permissions, timeouts and structured errors), graphite `--rh-*` CSS variables, strict `wry` CSP and host-side enforcement rules, channel-level `roomPlugins` REST / WS contract (`web-extension` only), and the first-open trust dialog
- [specs/plugin-v2-cross-platform-draft.md](./specs/plugin-v2-cross-platform-draft.md) — **[Draft · Long-Term]** Full cross-platform (including Web & Mobile) V2 plugin architecture draft
- [specs/error-codes.md](./specs/error-codes.md) — Unified error code table for REST / WS / transport layers

### Deployment & Compliance (`deploy/`)
- [deploy/config.example.yaml](./deploy/config.example.yaml) — Docker-free single-package configuration template
- [deploy/self-host-guide.md](./deploy/self-host-guide.md) — Unzip-and-run deployment guide, ports/NAT checklist, `doctor` diagnostics, and system service setup
- [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md) — Third-party open-source license notices (including EasyTier LGPL-3.0 and Pion WebRTC MIT)

## Shared Conventions

1. **Naming**
   - REST JSON & WebSocket payloads: `camelCase`
   - YAML configuration & SQL columns: `snake_case`
2. **Resource ID Prefixes (ULID)**
   - User `u_`, Channel `ch_`, Message `msg_`, Attachment `att_`, Invite `inv_`, Session `sess_`, Audit Log `aud_`
3. **Transport Mode Enums**
   - Channel policy `transportMode`: `auto` | `server` | `p2p`
   - Runtime path `activeTransport`: `sfu` | `p2p_direct` | `p2p_relayed`
   - Privacy flag: `privacyRelayOnly` (`boolean`, forces SFU / relay to hide public IP)
4. **4-Tier Opus Audio Profiles (multi-bitrate coexistence in the same channel)**
   - `low` (32 kbps / 40ms) · `voice` (64 kbps, default) · `high` (96 kbps) · `music` (128 kbps, DSP bypass)
5. **RBAC Roles**: `owner` | `admin` | `moderator` | `member` | `guest`
6. **Standard Capabilities**: `voice.opus`, `mesh.easytier`, `game.lan`, `storage.presign`

## Local Validation & CI / Release

- **Validate the Plugin V2 contract locally** (JSON Schemas, fixtures, Ed25519 test vectors; stdlib only, cross-checked automatically when `jsonschema` / `cryptography` are installed):
  ```bash
  python scripts/validate_plugin_specs.py
  ```
- **Validate OpenAPI 3.1 YAML locally**:
  ```bash
  python -c "import yaml; d = yaml.safe_load(open('specs/openapi.yaml', encoding='utf-8')); print(d['openapi'], 'paths:', len(d['paths']))"
  ```
- **GitHub Actions workflows**:
  - `.github/workflows/ci.yml` — Validates documentation, `specs/openapi.yaml`, and the Plugin V2 schemas / fixtures / signature test vectors.
  - `.github/workflows/release.yml` — Packages documentation archive and publishes GitHub Releases on `v*` tags.

## Licenses

See [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md) for third-party licensing details (EasyTier LGPL-3.0, Pion WebRTC MIT, etc.).
