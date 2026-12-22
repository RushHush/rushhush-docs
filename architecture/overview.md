# RushHush 总体架构设计（v2.1 定稿）

## 1. 核心目标与已定选型

| 决策项 | 定稿方案 |
| :--- | :--- |
| **核心定位** | 轻量化、低延迟、零云依赖、全平台一致体验的自托管语音聊天软件 |
| **双模传输** | **LiveKit SFU（Server 转发）** + **原生 Opus-over-EasyTier 用户态 P2P** |
| **隐私策略** | 频道级 `auto` / `server` / `p2p` + 用户本地 `privacyRelayOnly`（强制隐藏公网 IP） |
| **EasyTier 集成与合规** | Server / Desktop 使用独立 Sidecar 进程 `easytier-core`；Mobile 使用动态库（`.so` / `.framework`），隔离满足 LGPL-3.0 |
| **移动端** | **Flutter**（LiveKit Flutter SDK + FFI + 后台保活/CallKit） |
| **服务端部署** | **无 Docker 解压即用发行包**：Go Supervisor 统一托管 `rushhush-server` + `livekit-server` + `easytier-core`（内置 `certmagic` 自动 HTTPS、SQLite、内嵌 Web 静态包） |

## 2. 系统架构图

> **同源发布与前端复用**：`rushhush-web/dist` 通过 Go `go:embed` 直接内嵌于 `rushhush-server`（`/` 客户端、`/admin` 管理端、`/api/v1` API、`/ws` 信令同域零跨域），且 `rushhush-desktop`（Tauri v2）直接复用同一套 `rushhush-web` 前端代码。
> **游戏局域网联机**：仅在 `Server Admin`、`Desktop` 与 `Mobile` 端开放 EasyTier TUN 联机配置，Web 客户端不启用。
> **房间级可见性隔离**：无需修改 EasyTier 源码——服务端单进程开启 `--relay-network-whitelist "rh-<randomServerId>-* rhg-<randomServerId>-*"` 与 `--relay-all-peer-rpc`，客户端默认开启 `--private-mode true` 并按频道分配独立 `network_name` + 随机 `network_secret`。

```mermaid
flowchart TB
    subgraph Clients["客户端层"]
        DESK["rushhush-desktop (Tauri v2)\n内置 easytier-core Sidecar\nServer SFU + 原生 Opus P2P"]
        MOB["rushhush-mobile (Flutter)\n内置 libeasytier_ffi / EasyTier.framework\nServer SFU + 原生 Opus P2P"]
        WEB["rushhush-web (浏览器 / PWA)\n主力走 Server SFU"]
    end

    subgraph Host["自托管服务器 (单发行包，Go Supervisor 托管)"]
        SUP["rushhush-server (Go 主进程)\nREST API / WSS 信令 / MeshTicket\n内嵌 Web 静态包 + certmagic 自动 HTTPS\nSupervisor / 日志聚合 / 自检"]
        LK["livekit-server (子进程)\nWebRTC SFU + 内置 STUN/TURN(TLS)"]
        ET["easytier-core (子进程)\n无 TUN / 私有引导与中继兜底"]
        DATA["data/ 本地目录\nSQLite (WAL) / 上传文件 / TLS 证书 / 运行时配置"]
    end

    Clients -->|"HTTPS / WSS"| SUP
    SUP -->|"本地 API + Webhook + 进程托管"| LK
    SUP -->|"本地 RPC + 配置生成 + 进程托管"| ET
    SUP --> DATA

    DESK <-->|"EasyTier 直连 P2P (Opus 用户态加密)"| MOB
    DESK -.->|"打洞失败时私有中继"| ET
    MOB -.->|"打洞失败时私有中继"| ET

    WEB <-->|"WebRTC DTLS-SRTP"| LK
    DESK <-->|"SFU / 大房间 / 隐私或 Web 回退"| LK
    MOB <-->|"SFU / 大房间 / 隐私或 Web 回退"| LK
```

## 3. 双模传输抽象（`TransportAdapter`）

客户端业务逻辑（频道列表、权限、静音/闭麦/PTT、说话指示灯、独立音量滑块、伴随文字）与底层媒体传输完全解耦：

- `SfuTransport`：对接服务端 `livekit-server`（Web / Desktop / Mobile 全端支持）。
- `EasyTierP2PTransport`：通过内置 `easytier-core` 建立的用户态加密通道收发原生 Opus 帧（Desktop / Mobile 支持；默认免提权、不创建系统 TUN 网卡、不抢占系统代理）。

### `auto` 模式切换状态机

```mermaid
stateDiagram-v2
    [*] --> Joining: 加入语音频道
    Joining --> SFU_Active: 强制 server / Web 成员 / 有人开 privacyRelayOnly / 人数超阈值
    Joining --> P2P_Probing: 全为原生端且人数 <= p2pMaxPeers

    P2P_Probing --> P2P_Direct: EasyTier 打洞成功且 RTT 达标
    P2P_Probing --> P2P_Relayed: 打洞失败但私有中继可用
    P2P_Probing --> SFU_Active: 探测超时 / 不可达 / 触发回退

    P2P_Relayed --> P2P_Direct: 后台持续尝试穿透升级
    P2P_Direct --> SFU_Active: Web 加入 / 开启 privacyRelayOnly / 超人数 / 手动切 Server
    P2P_Relayed --> SFU_Active: SFU 延迟显著更低

    SFU_Active --> P2P_Probing: 条件重新满足 (可配置)
```

### 无缝切换原则（Make-Before-Break）
1. 服务端判断需要从 P2P 切换到 SFU 时，通过 WebSocket 下发 `transport.switch`（附带最新 `rtcToken`）。
2. 客户端先建立目标通道（SFU），确认音轨收发就绪后，再关闭旧通道（P2P），尽量避免听感断音。
3. UI 始终展示当前实际连接状态徽标：`P2P 直连 (XXms)` / `EasyTier 中继 (XXms)` / `Server 转发 (XXms)`。

## 4. 音频参数基线

| 参数 | 人声模式（`voice`，默认） | 高保真/音乐模式（`music`） |
| :--- | :--- | :--- |
| 编码器 | Opus (`voip`) | Opus (`audio`) |
| 采样率 / 帧长 | 48kHz / 20ms | 48kHz / 20ms |
| 声道 | 单声道（Mono） | 立体声（Stereo） |
| 目标码率 | 32–48 kbps | 96–128 kbps |
| DTX（静音抑制） | 开启 | 关闭 |
| FEC / RED | 开启 | 可选开启 |
| 降噪 | WebRTC APM NS（桌面可选 RNNoise） | 关闭 |

## 5. 数据模型（核心表）

- `server_settings`：实例名称、准入策略（`registration_mode`、`allow_guest`）、默认传输参数（`default_transport_mode`、`p2p_max_peers`）、可选备用引导节点。
- `users`：用户 ID、用户名、昵称、Argon2id 密码哈希、头像、角色、是否访客。
- `sessions`：Refresh Token 哈希、设备名、平台（`web`/`desktop`/`ios`/`android`）、过期时间与吊销标记。
- `invites`：邀请码、创建者、最大使用次数、已用次数、过期时间。
- `channels`：父频道、名称、类型（`category`/`voice`/`text`）、人数上限、密码哈希、排序、是否临时、`transport_mode`、`p2p_max_peers`、`audio_profile`。
- `messages` & `attachments`：频道伴随文字消息与附件元数据。
- `audit_logs`：关键管理与安全操作审计记录。
- 实时在线状态、语音频道成员列表、静音/闭麦状态、当前 `MeshTicket` 密钥版本存放于服务端内存（未来多节点可扩展至 Redis）。

## 6. 分阶段路线图

- **Phase 0（当前）**：文档与协议契约定稿、5 仓库脚手架初始化。
- **Phase 1**：`rushhush-server`（Supervisor + `livekit-server` + `easytier-core` + `certmagic` + SQLite）与 `rushhush-web` 跑通无 Docker 语音闭环。
- **Phase 2**：`rushhush-desktop`（Tauri v2 + `easytier-core` Sidecar + 原生 Opus-over-EasyTier P2P + 双模切换 + 全局 PTT + 托盘）。
- **Phase 3**：`rushhush-mobile`（Flutter + LiveKit + 动态库 FFI P2P + 后台保活/CallKit + 蓝牙路由）。
- **Phase 4**：屏幕共享、RNNoise、游戏悬浮窗、桌面可选 TUN 虚拟局域网联机、E2EE（SFrame）、Bot API。
