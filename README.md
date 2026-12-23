# RushHush Docs

**简体中文** · [English](./README.en.md)

**RushHush** 是一款全平台、可自托管、支持 **Server 转发（内嵌 Pion WebRTC 音频 SFU）** 与 **EasyTier 直连 P2P** 双模传输的语音聊天软件。

本仓库是所有客户端与服务端的**架构设计、跨端协议契约与 UI 视觉规范唯一事实源（Single Source of Truth）**。

## 为什么叫 RushHush？

> **Rush for latency, Hush for noise & privacy.**（极速低延迟，静谧护隐私）

- **Rush（极速响应）**：依托原生 Opus 多档编码（`32k / 64k / 96k / 128k`）与 EasyTier 用户态 P2P 直连（及按需开启的 TUN 局域网联机），尽量缩短端到端语音与开黑延迟。
- **Hush（静谧与私密）**：通过端侧 AI 降噪（DeepFilterNet3 / RNNoise）过滤键盘与环境底噪，同时提供 `privacyRelayOnly`、私密网络隔离与零云依赖的自托管模式隐藏真实公网 IP。

## 仓库生态地图

| 仓库 | 技术栈 | 职责 |
| :--- | :--- | :--- |
| [`rushhush-docs`](https://github.com/RushHush/rushhush-docs) | Markdown / OpenAPI 3.1 / YAML / Pencil | 架构设计、REST / WS / MeshTicket / 存储 / 插件协议契约、四端 UI 设计稿与部署指南 |
| [`rushhush-server`](https://github.com/RushHush/rushhush-server) | Go 1.25 + 内嵌 Pion WebRTC v4 SFU + SQLite + `certmagic` | 单二进制自托管服务端：REST API、WS 信令、音频 SFU、多后端对象存储、能力协商、内嵌 Web UI、EasyTier Supervisor |
| [`rushhush-web`](https://github.com/RushHush/rushhush-web) | React 19 + TypeScript + Vite + Zustand + RNNoise WASM | Web / PWA 客户端与 `/admin` 管理后台（默认内嵌于 `rushhush-server`） |
| [`rushhush-desktop`](https://github.com/RushHush/rushhush-desktop) | 纯 Rust `iced 0.14` + `cpal 0.18` + DeepFilterNet3 / RNNoise | 零 WebView 原生多窗口桌面端：透明可穿透游戏悬浮窗、V1 进程外 Sidecar 插件宿主、独立 `rushhush-plugin-easytier` 双会话插件、频道协同 EasyTier 配置页 |
| [`rushhush-mobile`](https://github.com/RushHush/rushhush-mobile) | Flutter (Dart) + EasyTier FFI 接口 | iOS / Android 移动客户端（多实例管理、语音频道与聊天、Game LAN、LGPL-3.0 动态库接口） |
| [`rushhush-website`](https://github.com/RushHush/rushhush-website) | Vue 3 + TypeScript + Vite | 官方网站前端，自动部署至 [GitHub Pages](https://rushhush.github.io/rushhush-website/) |

## 文档索引

### 架构设计（`architecture/`）
- [architecture/overview.md](./architecture/overview.md) — 总体架构、内嵌 Pion SFU、双模传输状态机、Desktop 进程外 Sidecar 插件宿主与 LGPL-3.0 合规策略

### UI 与交互设计（`design/`）
- [design/ui-spec.md](./design/ui-spec.md) — 中性石墨灰视觉 Token、双环说话头像、三段式语音底座、三按钮悬停弹窗、独立静音/闭麦、管理员频道配置、成员右键菜单、文件与对象存储界面、游戏内悬浮窗（锁定穿透/解锁编辑态 + `OverlayBadge`）、插件管理页与 **EasyTier 详细配置页（7.4）**
- [design/rushhush-ui.pen](./design/rushhush-ui.pen) — 四端可视化设计稿（Server / Web / Desktop / Mobile，含「插件管理与扩展槽位 (V1)」「EasyTier 详细配置」「游戏内悬浮窗与托盘」）

### 跨端协议规范（`specs/`）
- [specs/openapi.yaml](./specs/openapi.yaml) — REST API 契约（OpenAPI 3.1，前缀 `/api/v1`，含 `ServerInfo.capabilities` 与 `join.capabilities.features`）
- [specs/ws-events.md](./specs/ws-events.md) — WebSocket 信令信封、`auth.hello`、`session.capabilities_update` 热更新、心跳、快照恢复与全部事件定义
- [specs/mesh-ticket.md](./specs/mesh-ticket.md) — EasyTier 动态组网票据（`MeshTicket`）、密钥轮换与原生 Opus-over-EasyTier 帧规范
- [specs/storage-and-attachments.md](./specs/storage-and-attachments.md) — 多后端对象存储（`local` / `aliyun_oss` / `s3`）、预签名直传/代理上传、缩略图与孤儿附件清理规范
- [specs/plugin-architecture.md](./specs/plugin-architecture.md) — V1 插件化架构定稿与 V2 路线图（OS IPC 安全加固、9B 分帧、双向 EOF 清理、120 行日志环形缓冲、双会话 EasyTier、`mesh.config.*` RPC 与能力协商）
- [specs/plugin-v2-server-desktop.md](./specs/plugin-v2-server-desktop.md) — **[Draft · 优先]** V2 插件化架构（Server & Desktop 优先实施版：`wasmtime`/`wazero`、独立 `wry` 自定义 UI 窗口、`.rhplugin` + `Ed25519`、`roomPlugins`）
- [specs/plugin-package-and-registry.md](./specs/plugin-package-and-registry.md) — **[Frozen · Phase 2A]** `.rhplugin` 包格式、`manifest.json` v2 / `hashes.json` / `signature.json` / `index.json` JSON Schema（[`specs/schemas/`](./specs/schemas/)）、`Ed25519` 规范化签名与验证流程、V1 兼容映射、官方插件库 `rushhush-plugins` 目录与发布校验
- [specs/plugin-bridge-sdk.md](./specs/plugin-bridge-sdk.md) — **[Frozen · Phase 2B]** `RushHushPluginBridge` JS SDK（`postMessage` 信封、方法/事件与权限 1:1 映射、超时与结构化错误）、石墨灰 `--rh-*` CSS Variables、`wry` 严格 CSP 与宿主侧强制规则、频道级 `roomPlugins` REST / WS 契约（仅 `web-extension`）与首次打开信任确认框
- [specs/plugin-v2-cross-platform-draft.md](./specs/plugin-v2-cross-platform-draft.md) — **[Draft · 长期]** V2 全平台（含 Web 与移动端）插件架构长期草案
- [specs/error-codes.md](./specs/error-codes.md) — REST / WS / 客户端传输层统一错误码表

### 部署与合规（`deploy/`）
- [deploy/config.example.yaml](./deploy/config.example.yaml) — 无 Docker 单文件发行包配置模板
- [deploy/self-host-guide.md](./deploy/self-host-guide.md) — 解压即用部署指南、端口/NAT 清单、`doctor` 自检与系统服务安装
- [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md) — 第三方开源许可证声明（含 EasyTier LGPL-3.0 与 Pion WebRTC MIT）

## 跨端统一约定

1. **命名规范**
   - REST JSON 与 WebSocket Payload：统一 `camelCase`。
   - YAML 配置与 SQL 列名：统一 `snake_case`。
2. **资源 ID 前缀（ULID）**
   - 用户 `u_`、频道 `ch_`、消息 `msg_`、附件 `att_`、邀请码 `inv_`、会话 `sess_`、审计日志 `aud_`。
3. **传输模式枚举**
   - 频道策略 `transportMode`：`auto` | `server` | `p2p`
   - 实际运行路径 `activeTransport`：`sfu` | `p2p_direct` | `p2p_relayed`
   - 隐私开关：`privacyRelayOnly`（`boolean`，强制走 SFU / 中继隐藏真实公网 IP）
4. **四档 Opus 音质（支持同频道多码率共存）**
   - `low`（32 kbps / 40ms）· `voice`（64 kbps，默认）· `high`（96 kbps）· `music`（128 kbps，旁路降噪）
5. **角色枚举（RBAC）**：`owner` | `admin` | `moderator` | `member` | `guest`
6. **标准能力标识（`capabilities`）**：`voice.opus`、`mesh.easytier`、`game.lan`、`storage.presign`

## 本地校验与 CI / Release

- **本地校验插件 V2 契约**（JSON Schema、样例、Ed25519 测试向量；仅需 Python 标准库，安装 `jsonschema` / `cryptography` 后自动交叉校验）：
  ```bash
  python scripts/validate_plugin_specs.py
  ```
- **本地校验 OpenAPI 3.1 语法**：
  ```bash
  python -c "import yaml; d = yaml.safe_load(open('specs/openapi.yaml', encoding='utf-8')); print(d['openapi'], 'paths:', len(d['paths']))"
  ```
- **GitHub Actions 工作流**：
  - `.github/workflows/ci.yml`：自动校验文档、`specs/openapi.yaml` 语法完整性，以及插件 V2 Schema / 样例 / 签名测试向量。
  - `.github/workflows/release.yml`：推送 `v*` 标签时打包文档归档并发布 GitHub Release。

## 许可证说明

本项目文档按仓库约定维护，第三方组件（EasyTier LGPL-3.0、Pion WebRTC MIT 等）许可声明详见 [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md)。
