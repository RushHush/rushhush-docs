# RushHush 总体架构设计（v2.2 定稿）

## 1. 核心目标与已定选型

| 决策项 | 定稿方案 |
| :--- | :--- |
| **核心定位** | 轻量化、低延迟、零云依赖、全平台一致体验的自托管语音聊天软件 |
| **双模传输** | **内嵌 Pion WebRTC 音频 SFU（Server 转发）** + **原生 Opus-over-EasyTier 用户态 P2P** |
| **隐私策略** | 频道级 `auto` / `server` / `p2p` + 用户本地 `privacyRelayOnly`（强制隐藏公网 IP） |
| **EasyTier 集成与合规** | Desktop 通过进程外 Sidecar 插件 `rushhush-plugin-easytier`（兼容 Builtin Fallback）隔离管理 `easytier-core`；Server 使用独立 Sidecar `easytier-core`；Mobile 使用动态库（`.so` / `.framework`），全面满足 LGPL-3.0 |
| **移动端** | **Flutter**（原生 WebRTC + FFI + 后台保活/CallKit） |
| **服务端部署** | **无 Docker 解压即用发行包**：`rushhush-server` 单文件内置 API / WS 信令 / Pion WebRTC SFU / SQLite / `certmagic` / Web 静态包，Supervisor 仅托管 `easytier-core` 一个子进程 |

## 2. 系统架构图

> **同源发布与前端复用**：`rushhush-web/dist` 通过 Go `go:embed` 直接内嵌于 `rushhush-server`（`/` 客户端、`/admin` 管理端、`/api/v1` API、`/ws` 信令同域零跨域），且 `rushhush-desktop`（Tauri v2）直接复用同一套 `rushhush-web` 前端代码。
> **游戏局域网联机**：仅在 `Server Admin`、`Desktop` 与 `Mobile` 端开放 EasyTier TUN 联机配置，Web 客户端不启用。
> **房间级可见性隔离**：无需修改 EasyTier 源码——服务端单进程开启 `--relay-network-whitelist "rh-<randomServerId>-* rhg-<randomServerId>-*"` 与 `--relay-all-peer-rpc`，客户端默认开启 `--private-mode true` 并按频道分配独立 `network_name` + 随机 `network_secret`。

```mermaid
flowchart TB
    subgraph Clients["客户端层"]
        DESK["rushhush-desktop (纯 Rust iced 0.14)\nPluginHost + rushhush-plugin-easytier Sidecar\nServer SFU + 原生 Opus P2P"]
        MOB["rushhush-mobile (Flutter)\n内置 libeasytier_ffi / EasyTier.framework\nServer SFU + 原生 Opus P2P"]
        WEB["rushhush-web (浏览器 / PWA)\n主力走 Server SFU"]
    end

    subgraph Host["自托管服务器 (单发行包，双进程)"]
        SUP["rushhush-server (Go 主进程)\nREST API / WSS 信令 / MeshTicket\n内嵌 Pion WebRTC 音频 SFU (UDP Mux :7882)\n内嵌 Web 静态包 + certmagic 自动 HTTPS"]
        ET["easytier-core (子进程)\n无 TUN / 私有引导与中继兜底"]
        DATA["data/ 本地目录\nSQLite (WAL) / 上传文件 / TLS 证书 / 运行时配置"]
    end

    Clients -->|"HTTPS / WSS"| SUP
    SUP -->|"本地 RPC + 配置生成 + 进程托管"| ET
    SUP --> DATA

    DESK <-->|"EasyTier 直连 P2P (Opus 用户态加密)"| MOB
    DESK -.->|"打洞失败时私有中继"| ET
    MOB -.->|"打洞失败时私有中继"| ET

    WEB <-->|"WebRTC DTLS-SRTP (UDP :7882)"| SUP
    DESK <-->|"SFU / 大房间 / 隐私或 Web 回退"| SUP
    MOB <-->|"SFU / 大房间 / 隐私或 Web 回退"| SUP
```

## 3. 双模传输抽象（`TransportAdapter`）

客户端业务逻辑（频道列表、权限、静音/闭麦/PTT、说话指示灯、独立音量滑块、伴随文字）与底层媒体传输完全解耦：

- `SfuTransport`：通过原生 `RTCPeerConnection` 与 `/ws` 信令直连服务端内嵌 Pion WebRTC 音频 SFU（Web / Desktop / Mobile 全端支持，Web 端零第三方 RTC SDK 依赖）。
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
1. 服务端判断需要从 P2P 切换到 SFU 时，通过 WebSocket 下发 `transport.switch`（附带 `rtc.iceServers` 与模式信息）。
2. 客户端先建立目标通道（Pion WebRTC SFU），确认音轨收发就绪后，再关闭旧通道（P2P），尽量避免听感断音。
3. UI 始终展示当前实际连接状态徽标：`P2P 直连 (XXms)` / `EasyTier 中继 (XXms)` / `Server 转发 (XXms)`。

### Desktop 进程外 Sidecar 插件宿主（V1）

详见 [specs/plugin-architecture.md](../specs/plugin-architecture.md)：

- **Zero-ABI 进程隔离**：`rushhush-desktop`（`iced 0.14`）通过 `PluginHost` 经裸 OS IPC（Windows Named Pipe 开启 `first_pipe_instance` + `reject_remote_clients`，Unix UDS 权限 `0600` 并随 drop 自动 unlink，9 字节 Little-Endian 分帧 + 256-bit `RUSHHUSH_PLUGIN_TOKEN` 首帧鉴权，支持可选 `sha256` 二进制校验）托管外置 Sidecar 插件进程。
- **`rushhush-plugin-easytier` 与双独立会话**：独立可执行文件封装 `easytier-core`，内部以两个互不干扰的 `SidecarManager` 槽位分别托管 `voice`（`--no-tun`）与 `game_lan`（`TUN`），启动 Game LAN 不会中断活跃语音 P2P；缺失外置插件二进制时自动启用 `BuiltinFallback` 兼容旧版随包裸 `easytier-core`。
- **双向进程清理与管道防死锁**：宿主在 IPC EOF/崩溃时立即清空对应 UI 槽位、标记 `Crashed` 并广播 `CapabilitiesChanged`；插件端持续监听宿主读端 EOF，一旦宿主退出或被强杀立即 `kill/wait` 清理全部子进程（防止孤儿 TUN 网卡或端口残留）；子进程 `stdout`/`stderr` 异步排空至 120 行有界环形缓冲区。
- **动态能力协商**：Desktop 不再硬编码 `supportsEasyTierP2p: true`，而是从 `PluginHost` 实时推导并在 `GET /api/v1/server/info`、`POST /api/v1/channels/{channelId}/join`、`auth.hello` 以及运行期热更新事件 `session.capabilities_update` 中保持一致；停用或崩溃时服务端自动触发 `evaluateTransport` 并经 `transport.switch` 无缝回退 SFU。

## 4. 音频参数基线

| 参数 | 省流模式（`low`） | 标准人声（`voice`，默认；兼容别名 `standard`） | 高清语音（`high`） | 高保真/音乐（`music`） |
| :--- | :--- | :--- | :--- | :--- |
| 编码器 | Opus (`lowdelay` / `voip`) | Opus (`lowdelay` / `voip`) | Opus (`lowdelay` / `voip`) | Opus (`audio`) |
| 采样率 / 帧长 | 48kHz / **40ms**（包头开销减半） | 48kHz / 20ms | 48kHz / 20ms | 48kHz / 20ms |
| 声道 | 单声道（Mono） | 单声道（Mono） | 单声道（Mono） | 立体声（Stereo，Web）/ 单声道全频（Desktop 麦） |
| 目标码率 | **32 kbps** | **64 kbps** | **96 kbps** | **128 kbps** |
| DTX（静音抑制） | 开启 | 开启 | 开启 | 关闭 |
| In-band FEC | 开启 | 开启 | 开启 | 关闭 |
| 降噪 | Web：`WebRTC NS` / `RNNoise WASM`；Desktop：纯 Rust `RNNoise` + `DeepFilterNet3`；Mobile：系统硬件 NS（+ 80Hz 高通 & VAD 噪声门） | 同左 | 同左 | 自动旁路关闭 |

**同频道多码率共存**：Opus 每个音频包首字节（TOC）自描述模式、带宽、帧长与声道，且 P2P（每发送者独立 `JitterBuffer + Decoder`）与 SFU（每发送者独立 RTP Track 透传不转码）均天然隔离各发端状态，解码缓冲区预留 `60ms`（`2880` 采样）。因此同一频道采用 **「频道上限」+「个人发送档位」** 双层规则：

- 管理员通过 `channel.audioProfile` 设定频道最高音质上限（`low` / `voice` / `high` / `music`）；
- 每个用户可在本地选择发送档位（`跟随频道` / `省流 32k` / `标准 64k` / `高清 96k` / `音乐 128k`）并可选开启 **弱网自动降码率**；
- 实际编码档位取 `min(频道上限, 个人偏好, 弱网自适应上限)`，仅当生效档位为 `music` 时旁路降噪；
- 通话中切换码率无需重连或重新协商（Web 调用 `RTCRtpSender.setParameters()`，Desktop 动态调用编码器 `set_bitrate()` / 热切换帧长）。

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

- **Phase 0**：文档与协议契约定稿、5 仓库脚手架初始化。
- **Phase 1（已完成）**：`rushhush-server`（内嵌 Pion WebRTC 音频 SFU + `easytier-core` Sidecar + `certmagic` + SQLite）与 `rushhush-web`（原生 WebRTC + RNNoise WASM 降噪）跑通无 Docker 双进程语音闭环。
- **Phase 2（已完成核心与桌面壳）**：`rushhush-desktop`（Tauri v2 GUI + `custom-protocol` + `easytier-core` Sidecar + `cpal` 原生音频 + 纯 Rust `RNNoise` / `DeepFilterNet3` + 游戏局域网联机 TUN / TOML 导出）。
- **Phase 3**：`rushhush-mobile`（Flutter + 原生 WebRTC + 动态库 FFI P2P + 后台保活/CallKit + 蓝牙路由）。
- **Phase 4**：屏幕共享、RNNoise、内嵌可选 `pion/turn` 中继、游戏悬浮窗、E2EE（SFrame）、Bot API。
