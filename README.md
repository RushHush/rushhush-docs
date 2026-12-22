# RushHush Docs

**简体中文** · [English](./README.en.md)

**RushHush** 是一款全平台、可自托管、支持 **Server 转发（内嵌 Pion WebRTC 音频 SFU）** 与 **EasyTier 直连 P2P** 双模传输的语音聊天软件。

本仓库是所有客户端与服务端的**架构与协议规范唯一事实源（Single Source of Truth）**。

## 为什么叫 RushHush？

> **Rush for latency, Hush for noise & privacy.**（极速低延迟，静谧护隐私）

- **Rush（极速响应）**：代表低延迟实时语音与游戏开黑节奏——依托原生 Opus 编码与 EasyTier 用户态 P2P 直连（及按需开启的 TUN 局域网联机），尽量缩短端到端通信延迟。
- **Hush（静谧与私密）**：代表纯净人声与零云依赖的自托管隐私——通过端侧 AI 降噪（DeepFilterNet3 / RNNoise）过滤环境杂音只留清晰人声，同时提供 `privacyRelayOnly` 与私密房间隔离机制隐藏真实公网 IP。

## 仓库地图

| 仓库 | 技术栈 | 职责 |
| :--- | :--- | :--- |
| `rushhush-docs` | Markdown / OpenAPI 3.1 / YAML | 架构设计、REST / WS / MeshTicket 协议契约、部署与排障文档 |
| `rushhush-server` | Go 1.25 + 内嵌 Pion WebRTC SFU + Supervisor + SQLite + `certmagic` | 控制面 API、WS 信令、内嵌纯 Go 音频 SFU、MeshTicket 签发、内嵌 Web 静态包、托管 `easytier-core` |
| `rushhush-web` | React + TypeScript + Vite + 原生 WebRTC | Web / PWA 客户端（零第三方 RTC SDK，主力走 Server SFU），同时作为桌面端 UI 核心 |
| `rushhush-desktop` | Tauri v2 (Rust + WebView) | Win / macOS / Linux 客户端，内置 `easytier-core` Sidecar、全局 PTT、托盘、原生 Opus P2P |
| `rushhush-mobile` | Flutter (Dart + FFI) | iOS / Android 客户端，原生 WebRTC、Opus P2P 动态库、后台保活/CallKit |

## 文档索引

### 架构设计
- [architecture/overview.md](./architecture/overview.md) — v2.2 总体架构、内嵌 Pion SFU、双模传输状态机与 LGPL-3.0 合规策略

### UI 设计（`design/`）
- [design/ui-spec.md](./design/ui-spec.md) — 视觉 Token、双环头像、三段式语音底座、三弹窗、独立静音/闭麦、客户端管理员频道配置及成员右键菜单规范
- [design/rushhush-ui.pen](./design/rushhush-ui.pen) — 四端 UI 设计稿（Server / Web / Desktop / Mobile，共 33 个画板）

### 跨端协议规范（`specs/`）
- [specs/openapi.yaml](./specs/openapi.yaml) — REST API 契约（OpenAPI 3.1，前缀 `/api/v1`）
- [specs/ws-events.md](./specs/ws-events.md) — WebSocket 信令信封、认证、心跳、快照恢复与全部事件定义
- [specs/mesh-ticket.md](./specs/mesh-ticket.md) — EasyTier 动态组网票据（`MeshTicket`）、密钥轮换与原生 Opus-over-EasyTier 帧规范
- [specs/error-codes.md](./specs/error-codes.md) — REST / WS / 客户端传输层统一错误码表

### 部署与合规（`deploy/`）
- [deploy/config.example.yaml](./deploy/config.example.yaml) — 无 Docker 发行包配置模板
- [deploy/self-host-guide.md](./deploy/self-host-guide.md) — 解压即用部署指南、端口/NAT 清单、`doctor` 自检与系统服务安装
- [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md) — 第三方开源许可证声明模板（含 EasyTier LGPL-3.0 与 Pion WebRTC MIT）

## 跨端统一约定

1. **命名规范**：
   - REST JSON 与 WebSocket Payload：统一 `camelCase`。
   - YAML 配置与 SQL 列名：统一 `snake_case`。
2. **资源 ID 前缀**（ULID）：
   - 用户 `u_`、频道 `ch_`、消息 `msg_`、附件 `att_`、邀请码 `inv_`、会话 `sess_`、审计日志 `aud_`。
3. **传输模式枚举**：
   - 频道策略 `transportMode`：`auto` | `server` | `p2p`
   - 实际运行路径 `activeTransport`：`sfu` | `p2p_direct` | `p2p_relayed`
   - 本地隐私选项：`privacyRelayOnly`（`boolean`，强制走 SFU / 中继隐藏公网 IP）
4. **角色枚举**：`owner` | `admin` | `moderator` | `member` | `guest`
