# RushHush 插件化架构与多端演进规范（V1 定稿 + V2 路线图）

> 本文档为 RushHush 插件化架构的正式规范（唯一事实源），覆盖 **V1（EasyTier 进程外插件化、IPC 安全加固、双向生命周期清理、声明式 UI 热拔插与服务端动态能力协商）** 及 **V2 演进边界**。已同步至 `architecture/overview.md`、`specs/openapi.yaml`、`specs/ws-events.md`、`design/ui-spec.md`。

---

## 1. 背景、现状与设计目标

### 1.1 现有架构基础

| 端 | 现状与已具备的解耦基础 |
| :--- | :--- |
| **Desktop (`rushhush-desktop`)** | 纯 Rust `iced 0.14` 多窗口客户端（`src-tauri/src/main.rs` + `ui_theme.rs`）；已通过 `src-tauri/src/sidecar.rs` 托管 `easytier-core` 子进程，通过 `p2p_bridge.rs` 与 `sfu_client.rs` 实现媒体与业务逻辑分离；支持 `image::Handle::from_rgba` 纹理渲染与透明多窗口游戏悬浮窗（`overlay.rs`）。 |
| **Server (`rushhush-server`)** | Go 单二进制内置 REST API / WS 信令 / Pion WebRTC 音频 SFU / SQLite / Web UI；已通过 `internal/blobstore/store.go` 验证 `BlobStore + Registry` 编译期驱动模式，并通过 `internal/supervisor/supervisor.go` 托管 `easytier-core` 子进程。V1 升级前 `internal/ws/hub.go` 仅追踪 `supportsP2P` 布尔值，`internal/sfu/sfu.go` 为单人单 Opus 音轨转发。 |

### 1.2 核心设计目标

1. **Desktop 真热拔插（Zero-ABI、崩溃隔离）**：不采用不稳定的 Rust `.dll`/`.so` ABI；以 **「进程外 Sidecar 插件 + 统一裸 OS IPC」** 为主体，支持插件在客户端运行时启停与崩溃隔离，子进程崩溃不影响主客户端 SFU 语音通话。
2. **UI 可热调整且视觉统一**：通过 **声明式 UI Schema + 宿主预设扩展槽位（Slots）** 与乐观本地草稿态（`PluginUiDrafts`），让插件在不重启的情况下向「设置 → 插件管理」、语音底座和游戏悬浮窗贡献控件与状态徽章，同时保证输入/拖动不阻塞在 IPC 往返上。
3. **重功能按需拆分与双向清理**：`easytier-core` 组网与局域网联机（Game LAN）封装为独立外置插件进程 `rushhush-plugin-easytier`，核心语音包体保持精简并持续满足 LGPL-3.0 进程隔离；宿主体面退出或强杀后，插件立即清理其子进程，避免孤儿 TUN 网卡或端口残留。
4. **Server 轻量协议适配、不破单文件模型**：Go 服务端不引入 `.so` 动态加载；V1 仅补齐 **动态能力协商（`capabilities`）与运行期热更新（`session.capabilities_update`）**，触发无缝 `transport.switch` 降级/恢复。
5. **开箱体验零退化**：内置 **Builtin Fallback** 适配层兼容历史随包裸 `easytier-core` 二进制，确保老版本打包与未安装外置插件二进制场景零回归。

---

## 2. 总体架构

```mermaid
flowchart TB
    subgraph Desktop["rushhush-desktop (主进程 · iced 0.14)"]
        UI["UI & Extension Slots\n(ui_theme.rs 渲染 UiNode + PluginUiDrafts 乐观草稿态)"]
        HOST["PluginHost & Registry\n(扫描 manifest.json / SHA-256 / 生命周期 / Builtin Fallback)"]
        IPC["OS IPC 总线\n(Named Pipe / UDS · 9B LE 分帧 · 256-bit Token 鉴权)"]
        MEDIA["Media Core\n(SfuClient / P2PBridge / AudioEngine)"]
    end

    subgraph Plugins["外置插件进程 (Sidecar Plugins)"]
        subgraph P_ET["rushhush-plugin-easytier (V1)"]
            SM_V["SidecarManager: voice\n(easytier-core --no-tun)"]
            SM_G["SidecarManager: game_lan\n(easytier-core TUN)"]
        end
        P_V2["V2 预留: plugin-screenshare / 第三方扩展\n(ShmFrame + MediaAudio/MediaVideo)"]
    end

    subgraph Server["rushhush-server (Go 单二进制)"]
        HUB["ws.Hub\nauth.hello + session.capabilities_update\n-> evaluateTransport -> transport.switch"]
        API["REST API\nGET /server/info (capabilities)\nPOST /channels/{id}/join (features)"]
        SFU["sfu.SFU\nV1 单人单音轨 / V2 多轨 RTP 透传"]
        SUP["Supervisor\n托管服务端 easytier-core"]
    end

    HOST <-->|"spawn / 双向 EOF 清理"| P_ET
    IPC <-->|"Hello/Control/Event/UiSpec/UiAction"| P_ET
    IPC -.->|"V2 预留帧 kind=7/8/9"| P_V2
    UI <--> HOST
    MEDIA <--> IPC
    Desktop <-->|"HTTPS / WSS (动态上报 capabilities) + WebRTC/P2P"| Server
```

---

## 3. Desktop 插件总线、安全与进程生命周期

### 3.1 插件目录优先级与 `manifest.json` 规范

插件查找优先级（高优先级同名 `id` 覆盖低优先级）：

1. **用户插件目录（`UserDir`）**：
   - Windows：`%APPDATA%\RushHush\plugins\<plugin-id>\manifest.json`
   - Unix：`$XDG_CONFIG_HOME/rushhush/plugins/<plugin-id>/manifest.json` 或 `~/.config/rushhush/plugins/<plugin-id>/manifest.json`
2. **随安装包内置插件目录（`BundledDir`）**：
   - `<exe_dir>/plugins/<plugin-id>/manifest.json`
   - 开发态回退：`<CARGO_MANIFEST_DIR>/plugins/<plugin-id>/manifest.json` 及同目录二进制探针 `<exe_dir>/rushhush-plugin-easytier(.exe)`
3. **内置兜底（`BuiltinFallback`）**：
   - 未发现任何外置 `rushhush.easytier` 二进制时，宿主自动注册内置 `rushhush.easytier` 描述符（能力 `["mesh.easytier", "game.lan"]`，槽位 `["SettingsPluginPanel", "VoiceDockAction", "OverlayBadge"]`），调用本地独立双槽 `SidecarManager` 管理裸 `easytier-core`。

**ID 校验约束（`sanitize_plugin_id`）**：仅允许 `[a-zA-Z0-9._-]`，长度 `1..=64`，禁止包含 `..`，防止路径穿越。

`plugins/rushhush.easytier/manifest.json` 示例：

```json
{
  "id": "rushhush.easytier",
  "name": "EasyTier P2P 与局域网联机",
  "version": "0.1.0",
  "apiVersion": 1,
  "kind": "sidecar",
  "entrypoints": {
    "windows-x86_64": "rushhush-plugin-easytier.exe",
    "windows-aarch64": "rushhush-plugin-easytier.exe",
    "linux-x86_64": "rushhush-plugin-easytier",
    "macos-aarch64": "rushhush-plugin-easytier",
    "macos-x86_64": "rushhush-plugin-easytier"
  },
  "sha256": {
    "windows-x86_64": "<optional-lowercase-hex>"
  },
  "capabilities": ["mesh.easytier", "game.lan"],
  "permissions": ["ipc.control", "net.local_loopback", "ui.slots"],
  "uiSlots": ["SettingsPluginPanel", "VoiceDockAction", "OverlayBadge"],
  "autoStart": true
}
```

> **二进制完整性校验**：当 `manifest.json` 中为当前平台（如 `windows-x86_64`）提供了 `sha256` 字段时，宿主启动前使用 `sha2` 计算实际二进制摘要并与期望值比对（不区分大小写）；不匹配时拒绝启动并记录错误状态。字段省略时允许本地开发/自编译二进制加载并标记 `sha256_verified = false`。

### 3.2 统一裸 OS IPC 通道与安全加固

无 TCP 端口冲突、无防火墙弹窗，采用 OS 原生本地通道与首帧随机令牌鉴权：

- **Windows（Named Pipe）**：
  - 路径：`\\.\pipe\rushhush-plugin-<host_pid>-<sanitized_id>-<nonce>`
  - 安全选项：`tokio::net::windows::named_pipe::ServerOptions::new().first_pipe_instance(true).reject_remote_clients(true)`，防止同名管道抢注与远程 SMB 客户端接入。
- **Linux / macOS（Unix Domain Socket）**：
  - 路径：`$XDG_RUNTIME_DIR/rushhush-plugin-<host_pid>-<sanitized_id>-<nonce>.sock`（若未设置 `XDG_RUNTIME_DIR` 则回退至 `/tmp`）
  - 安全选项：绑定后立即设置文件权限 `0600`，`Drop` 时自动 `unlink` 清理 socket 文件。
- **环境变量注入与首帧鉴权**：
  - `RUSHHUSH_PLUGIN_IPC=<pipe_or_sock_path>`
  - `RUSHHUSH_PLUGIN_ID=<id>`
  - `RUSHHUSH_PLUGIN_TOKEN=<64-hex-chars>`（256-bit 密码学随机令牌）
  - 插件连入后的第一帧必须为 `FrameKind::Hello` 并回传匹配 `token`、`pluginId`、`apiVersion`，否则宿主立即断开并终止子进程。

### 3.3 9 字节二进制分帧信封

Little-Endian 字节流分帧，单帧最大负载 `MAX_FRAME_LEN = 4 * 1024 * 1024`（4 MiB）：

```text
+----------------+----------+----------------+----------------------------+
| length (u32)   | kind (u8)| req_id (u32)   | payload ([u8; length])     |
+----------------+----------+----------------+----------------------------+
  4 bytes          1 byte     4 bytes          length bytes (<= 4 MiB)
```

| `kind` | 名称 | Payload 格式 | V1 状态 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `1` | `Hello` | JSON | **V1 已启用** | 插件首帧校验（`token`、`pluginId`、`apiVersion`、`capabilities`）。 |
| `2` | `ControlReq` | JSON | **V1 已启用** | 宿主 → 插件 RPC 请求（`method`、`params`，按 `req_id` 关联）。 |
| `3` | `ControlResp` | JSON | **V1 已启用** | 插件 → 宿主 RPC 响应（`ok` / `result` / `error`）。 |
| `4` | `Event` | JSON | **V1 已启用** | 双向异步事件（例如宿主下发语音状态，插件上报状态/宿主动作）。 |
| `5` | `UiSpec` | JSON | **V1 已启用** | 插件 → 宿主声明/更新其在各 Slot 内的 UI 树（`slot` + `version` + `nodes`）。 |
| `6` | `UiAction` | JSON | **V1 已启用** | 宿主 → 插件用户交互回传（`slot`、`controlId`、`action`、`value`）。 |
| `7` | `MediaAudio` | Binary | **V2 预留** | 裸编码音频帧（Opus + `streamId` / `timestampMs` / `flags`）。 |
| `8` | `MediaVideo` | Binary | **V2 预留** | 裸编码视频帧（H.264/VP8 + `keyframe` / `pts`）。 |
| `9` | `ShmFrame` | JSON | **V2 预留** | 共享内存纹理帧通知（`{ shmName, slotId, canvasId, width, height, seq }`）。 |

### 3.4 双向进程清理与管道防死锁约束

1. **宿主侧 EOF / 崩溃清理**：IPC 读写遇到 `EOF`、`BrokenPipe` 或协议错误时，宿主立即：
   - 将该插件运行态标记为 `Crashed(reason)`；
   - 清空该插件在所有 `PluginSlot` 下挂载的 `UiSpec` 节点与关联草稿态；
   - 向 UI 层投递 `HostEvent::PluginCrashed` 与 `HostEvent::CapabilitiesChanged`；
   - 客户端同步通过 WS `session.capabilities_update` 上报最新能力集合，确保通话中自动降级 SFU。
2. **插件侧 EOF 反向自清理（防止孤儿进程）**：插件持续监听与宿主之间的 IPC 读端；一旦读取返回 `EOF` 或连接错误（包括宿主被任务管理器强杀/`SIGKILL`），插件**必须立即对所有托管子进程（`voice` 与 `game_lan` 两个 `SidecarManager`）执行 `kill/wait` 清理后退出**，避免残留孤儿 `easytier-core`、占用端口或遗留 TUN 虚拟网卡。
3. **异步 stdout/stderr 排空与有界环形缓冲区**：`SidecarManager` 使用 `Stdio::piped()` 时必须为 `stdout` 与 `stderr` 分别启动后台读取线程，按行附加 `[stdout]` / `[stderr]` 前缀写入共享有界环形缓冲区（`VecDeque<String>`，上限 **120 行**），彻底杜绝子进程输出填满 OS 管道缓冲区导致的死锁。
4. **音频线程隔离与 UI 限额**：`cpal` 实时音频回调线程禁止执行任何 IPC I/O；单插件 `UiSpec` 限制节点数上限（`<= 256`）并节流刷新频率，防止异常插件拖垮渲染帧率。

---

## 4. 声明式 UI 热拔插方案（适配 `iced 0.14`）

插件通过 `FrameKind::UiSpec (5)` 提交跨语言 JSON UI 描述树，宿主使用 `ui_theme.rs` 的暗黑视觉 Token 动态渲染。

### 4.1 宿主扩展槽位（`PluginSlot`）

| 槽位 | 挂载位置 | 阶段 | 典型用途 |
| :--- | :--- | :--- | :--- |
| `SettingsPluginPanel` | 「设置 → 插件管理」右侧详情面板 | **V1** | 插件状态、启用/停用开关、运行日志/配置、快捷操作。 |
| `VoiceDockAction` | 主窗口左下三段式语音底座中行 | **V1** | 快捷入口按钮（如「局域网联机」）。 |
| `OverlayBadge` | 独立游戏悬浮窗顶部/尾部微栏 | **V1** | 轻量插件状态胶囊（如当前 P2P / Game LAN 状态指示）。 |
| `WorkspaceCustomTab` | 主工作区顶部/侧栏可选 Tab | V2 | 屏幕共享观看台、联机拓扑详情等大面板。 |
| `ChannelContextMenu` / `MemberContextMenu` | 频道/成员右键菜单 | V2 | 权限受控的扩展菜单项。 |
| `OverlayRow` | 游戏悬浮窗独立行 | V2 | 自定义扩展信息行。 |

### 4.2 声明式控件原语与乐观本地草稿态（`PluginUiDrafts`）

- **V1 支持原语（`UiNode`）**：
  - 布局容器：`Column`、`Row`、`Card`、`Divider`
  - 展示组件：`Text`（支持 `Primary` / `Secondary` / `Muted` / `Success` / `Warning` / `Danger` 与 `mono`）、`Badge`、`ProgressBar`
  - 交互组件：`Button`、`Toggle`、`Slider`、`Select`、`TextInput`
- **`iced 0.14` 交互流畅性保障（`PluginUiDrafts`）**：
  - `iced` 为纯受控即时模式 UI，若将每次击键或滑块拖动强绑定到 IPC 往返，会导致光标跳动与卡顿。
  - 宿主侧维护 `PluginUiDrafts`（按 `(plugin_id, slot, control_id)` 存储 `TextInput` / `Slider` / `Toggle` / `Select` 的乐观本地草稿值），用户输入/拖动时立即更新本地状态并异步投递 `UiAction` 给插件；仅在无活跃草稿或插件显式提交新版本且用户完成编辑后与插件状态对齐；插件停止或崩溃时同步清空其草稿态。
- **V2 预留原语**：`TextureCanvas { id, width, height }`（绑定 `ShmFrame` 共享内存与 `image::Handle::from_rgba` 零拷贝渲染）。

### 4.3 「设置 → 插件管理」与降级提示

- 主窗口设置新增 **「插件管理」** 页（`SettingsTab::Plugins`），展示已发现插件清单（来源徽标：`用户目录` / `内置包` / `内置兜底`、版本、SHA-256 校验状态、运行状态 `Running` / `Stopped` / `Crashed`、声明能力标签与热启停开关）。
- 当 `rushhush.easytier` 插件被停用、崩溃或缺失时，语音底座与「插件管理」面板展示清晰的降级提示（已自动回退至 `Server SFU` 转发，重新启用后自动协商恢复），避免用户困惑。

---

## 5. 核心功能接入与打包方案

### 5.1 独立外置插件二进制 `rushhush-plugin-easytier`

- 在 `rushhush-desktop/src-tauri/Cargo.toml` 中新增第二个二进制目标：
  ```toml
  [[bin]]
  name = "rushhush-plugin-easytier"
  path = "src/bin/plugin_easytier.rs"
  ```
- 新增清单文件 `rushhush-desktop/src-tauri/plugins/rushhush.easytier/manifest.json`。
- 发布流水线 `.github/workflows/release.yml` 在打包 `rushhush-desktop` 时一并打包 `plugins/rushhush.easytier/`（含对应平台 `rushhush-plugin-easytier` 可执行文件与 `manifest.json`）。
- 插件内 `easytier-core` 可执行文件查找顺序：插件目录 → `<exe_dir>` → `<exe_dir>/binaries` → `<CARGO_MANIFEST_DIR>/binaries`。

### 5.2 双独立托管会话（`voice` 与 `game_lan` 互不干扰）

`rushhush-plugin-easytier`（及 `BuiltinFallback`）内部持有**两个独立的 `SidecarManager` 槽位**：

- **`voice` 槽位**：以 `--no-tun` 无特权用户态模式运行，服务语音频道 P2P（本地 UDP 端口转发）。
- **`game_lan` 槽位**：以 `TUN` 虚拟网卡模式运行，服务游戏局域网联机。

启动、停止或重启 `game_lan` **绝不会终止或扰动** 正在运行的 `voice` 会话，反之亦然。

### 5.3 EasyTier 插件 RPC、`config.json` 与 `UiAction` 契约

- **RPC 方法（`ControlReq`）**：`mesh.voice.start`、`mesh.voice.stop`、`mesh.game_lan.start`、`mesh.game_lan.stop`、`mesh.stop_all`、`mesh.export_toml`、`mesh.status`、`mesh.config.get`、`mesh.config.set`、`mesh.config.reset`、`plugin.ping`。
- **插件独立配置持久化（`EasyTierUserConfig`）**：
  - Windows：`%APPDATA%\RushHush\plugins\rushhush.easytier\config.json`
  - Unix：`$XDG_CONFIG_HOME/rushhush/plugins/rushhush.easytier/config.json`（回退 `~/.config/rushhush/plugins/rushhush.easytier/config.json`）
  - 测试覆盖环境变量：`RUSHHUSH_EASYTIER_CONFIG_PATH`
  - 房间名（`networkName`）、密钥（`networkSecret`）、基础节点（`bootstrapPeers`）与默认 IP 始终来自当前 RushHush 频道的 `MeshTicket`；`EasyTierUserConfig` 仅保存传输调优、广播中继、NAT/隐私/加密、虚拟网卡/子网/端口转发、自定义内核路径与日志级别 5 组参数。
  - **合并边界**：`game_lan` 合并全部 5 组参数（含 `noTun`、IP 模式 `ticket/dhcp/static`、`extraPeers`、广播中继、KCP/QUIC、加密、子网/端口转发、SOCKS5、魔法 DNS）；`voice` 强制锁定 `enable_tun = false`、`private_mode = true` 与默认加密/票据 IP，仅继承安全网络层调优（`hostname`、`extraPeers`、`defaultProtocol`、`latencyFirst`、`disableIpv6`、`disableSymHolePunching`、`disableUpnp`、`consoleLogLevel`、`customBinaryPath`）。
- **标准 `UiAction` 转发宿主动作**：`btn_open_game_lan` → `open_game_lan`、`btn_open_config` → `open_easytier_config`、`btn_stop_voice` → `stop_voice`、`btn_stop_game_lan` → `stop_game_lan`、`btn_refresh` → `refresh_status`。

### 5.4 Builtin Fallback 兼容策略

当未检测到外置 `rushhush-plugin-easytier` 可执行文件、但环境中存在裸 `easytier-core` 时，`PluginHost` 自动启用内置 `BuiltinFallback` 适配层，复用同样的双槽 `SidecarManager` 接口并发布一致的 `UiSpec`（`SettingsPluginPanel`、`VoiceDockAction`、`OverlayBadge`），确保旧版本打包方式零回归。

---

## 6. Server 端协同改造与真实线协议对齐（`rushhush-server`）

Server 保持 **Go 单二进制解压即用** 架构。V1 严格对齐现有线上协议，仅做最小精准增量：

### 6.1 REST API 增量

1. **`GET /api/v1/server/info`（`protocol.ServerInfo`）**：
   - 保留 `p2pEnabled`、`sfuEnabled`、`gameLanEnabled` 等现有字段向后兼容；
   - 新增可选字段 `capabilities?: string[]`（例如 `["voice.opus", "mesh.easytier", "game.lan", "storage.presign"]`）。
2. **`POST /api/v1/channels/{channelId}/join`**：
   - **保持 `capabilities` 为 JSON 对象**（不改为数组，兼容旧客户端）：
     ```json
     {
       "password": "...",
       "privacyRelayOnly": false,
       "capabilities": {
         "supportsEasyTierP2p": true,
         "platform": "desktop",
         "features": ["voice.opus", "mesh.easytier", "game.lan"]
       }
     }
     ```
   - 服务端统一解析规则：当 `capabilities.supportsEasyTierP2p == true` **或** `capabilities.features` 包含 `"mesh.easytier"` 时，视为具备 EasyTier P2P 能力；否则自动路由至 SFU。

### 6.2 WebSocket 协议增量（对齐 `auth.hello`）

1. **握手首帧 `auth.hello`（非 `session.hello`）**：
   - 在现有 `{ accessToken, platform, supportsEasyTierP2p, privacyRelayOnly }` 基础上新增可选字段 `capabilities?: string[]`：
     ```json
     {
       "type": "auth.hello",
       "payload": {
         "accessToken": "...",
         "platform": "desktop",
         "supportsEasyTierP2p": true,
         "privacyRelayOnly": false,
         "capabilities": ["voice.opus", "mesh.easytier", "game.lan"]
       }
     }
     ```
   - 服务端将 `capabilities` 标准化存储至 `client.capabilities` 并同步至 `supportsP2P` 与 `VoiceMemberState`。
2. **新增客户端 → 服务端运行期热更新事件 `session.capabilities_update`**：
   - Payload：`{ "capabilities": ["voice.opus"] }`
   - 触发时机：用户在通话中于「设置 → 插件管理」启用/停用 `rushhush.easytier` 插件，或插件崩溃被宿主清理并触发 `HostEvent::CapabilitiesChanged`。
   - 服务端行为：更新当前 `client.capabilities`、`client.supportsP2P` 及所在语音频道的 `VoiceMemberState`；若该用户正处于语音频道中，立即调用 `evaluateTransport` 重新评估全房传输策略，并按需下发 `transport.switch`：
     - **停用 / 崩溃（移除 `"mesh.easytier"`）**：无缝切换至 `sfu` 转发，通话不中断；
     - **重新启用（恢复 `"mesh.easytier"`）**：若频道策略与人数允许（例如 `auto` / `p2p` 且无人强制 `privacyRelayOnly`），重新评估并恢复 P2P。

### 6.3 Desktop 动态能力上报

- Desktop 客户端移除原先硬编码的 `supportsEasyTierP2p: true`，统一从 `PluginHost` 实时计算当前有效能力集合：
  - `capabilities = host.active_capabilities()`
  - `supportsEasyTierP2p = capabilities.contains("mesh.easytier")`
- 在 `auth.hello`、`POST /api/v1/channels/{channelId}/join` 及运行期 `HostEvent::CapabilitiesChanged` → `session.capabilities_update` 三处保持一致。

---

## 7. V1 范围边界与 V2 演进清单

> **[Draft] 扩展草案**：近期优先落地的 **Server & Desktop** V2 插件规范见 [`plugin-v2-server-desktop.md`](./plugin-v2-server-desktop.md)；包含 Web 与移动端的完整六端长期愿景见 [`plugin-v2-cross-platform-draft.md`](./plugin-v2-cross-platform-draft.md)（均处 Draft 阶段）。

| 能力模块 | V1（本期落地） | V2（明确延后） |
| :--- | :--- | :--- |
| **Desktop 插件宿主 & IPC** | `PluginHost`、Named Pipe/UDS、9B LE 分帧、256-bit Token 鉴权、optional `sha256` 校验、双向 EOF 清理、120 行日志环形缓冲区 | 第三方市场/自动下载更新、远程签名信任链 |
| **帧类型保留** | 启用 `kind=1..=6`；**保留编号 `7 (MediaAudio)`、`8 (MediaVideo)`、`9 (ShmFrame)`** | 启用 `7/8/9` 承载音视频与共享内存纹理 |
| **EasyTier 插件化** | 独立 `rushhush-plugin-easytier` 二进制 + `manifest.json` + 双槽 `voice`/`game_lan` + Builtin Fallback + `release.yml` 打包 | 动态热升级替换运行中二进制 |
| **声明式 UI** | `SettingsPluginPanel`、`VoiceDockAction`、`OverlayBadge` + 12 个基础 `UiNode` 原语 + `PluginUiDrafts` 乐观草稿态 | `TextureCanvas` / OS 共享内存、`WorkspaceCustomTab`、右键菜单槽位、`theme.json`/`layout.json` 热重载 |
| **屏幕共享插件** | 仅预留架构位置与帧编号 | `rushhush.screenshare`（DXGI / PipeWire / ScreenCaptureKit 采集与硬编码） |
| **Server 协同** | `ServerInfo.capabilities`、`join` 请求 `features`、`auth.hello` `capabilities`、`session.capabilities_update` 热重评 `transport.switch` | SFU 按 `(sourceUserID, streamKind)` 多轨视频转发与 `media.publish`/`unpublish`/`state`、更多 `Supervisor` 子进程、Bot API & Webhooks |

---

## 8. 实施阶段与验收标准

| 阶段 | 范围 | 主要产出 | 验收标准 |
| :--- | :--- | :--- | :--- |
| **Desktop Core** | `rushhush-desktop/src-tauri` | `Cargo.toml`（`[[bin]] rushhush-plugin-easytier`）、`sidecar.rs`（120 行环形排空）、`plugin_manifest.rs`、`plugin_ipc.rs`、`plugin_ui.rs`、`plugin_host.rs`、`src/bin/plugin_easytier.rs`、`plugins/rushhush.easytier/manifest.json`、`tests/plugin_easytier_ipc.rs` | `cargo check --all-targets` 与 `cargo test` 全绿；端到端验证 `Hello`、双槽/RPC、`UiSpec`/`UiAction`、强杀插件后的清理与能力回收。 |
| **Desktop UI & Packaging** | `rushhush-desktop` | `main.rs`（`SettingsTab::Plugins`、三槽位渲染、`PluginUiDrafts`、降级提示）、`overlay.rs`（`OverlayBadge`）、`api_client.rs`（动态能力与 `session.capabilities_update`）、`commands.rs`、`.github/workflows/release.yml` | 热启停插件时 UI 槽位实时增减、输入/拖动不卡顿；不再硬编码 `supportsEasyTierP2p: true`；发行包包含 `plugins/rushhush.easytier/`。 |
| **Server Capability** | `rushhush-server` | `internal/protocol/types.go`、`internal/ws/hub.go`、`internal/api/server.go` | `go vet ./...` 与 `go test -race ./...` 全绿；覆盖 `auth.hello`、`join` `features` 兼容及通话中 `session.capabilities_update` 触发 `transport.switch` 降级/恢复单测。 |
| **Docs Sync** | `rushhush-docs` | `specs/plugin-architecture.md`、`architecture/overview.md`、`specs/openapi.yaml`、`specs/ws-events.md`、`design/ui-spec.md` | `openapi.yaml` YAML 解析校验通过，文档与真实线协议字段 100% 一致。 |
