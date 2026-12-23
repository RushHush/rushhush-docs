# RushHush 插件化架构规范（V2 · Server & Desktop 优先实施版）

> **状态：`Draft`（Server & Desktop 优先实施版）** — 本文档聚焦 **服务端（`rushhush-server`）** 与 **桌面端（`rushhush-desktop`）** 的近期落地设计；Web 客户端与移动客户端插件运行时延后实施，完整六端长期愿景见 [`plugin-v2-cross-platform-draft.md`](./plugin-v2-cross-platform-draft.md)；`.rhplugin` 包格式、`index.json` Schema 与 `Ed25519` 签名验证的**冻结契约**见 [`plugin-package-and-registry.md`](./plugin-package-and-registry.md)；`RushHushPluginBridge` JS SDK、`wry` 窗口 CSP、频道级 `roomPlugins` REST / WS 契约与首次打开信任确认框的**冻结契约**（Phase 2B）见 [`plugin-bridge-sdk.md`](./plugin-bridge-sdk.md)。本文档不替代已定稿的 V1 规范 [`plugin-architecture.md`](./plugin-architecture.md)。

---

## 1. 范围与优先级原则

### 1.1 本期范围

| 端 | 技术底座 | 本期目标 |
| :--- | :--- | :--- |
| **Desktop (`rushhush-desktop`)** | 纯 Rust `iced 0.14` + `rushhush-core`（Windows / macOS / Linux） | 落地 `.rhplugin` 包管理与签名校验、`wasmtime` 逻辑插件宿主、独立停靠/弹出 `wry` 自定义 UI 窗口、V1 OS IPC `sidecar` 增强，并预留 V2.5 CLAP `audio-dsp`。 |
| **Server (`rushhush-server`)** | Go 1.25 单二进制（`CGO_ENABLED=0`） | 保持零 CGO 单文件部署模型，落地纯 Go `wazero` 服务端逻辑插件宿主、频道级 `roomPlugins` 声明与动态 `capabilities` 协同。 |

### 1.2 协议前向兼容约定

本期虽然不开发 Web 端与移动端插件运行时，但所有对外契约（`manifest.json`、`capabilities`、`roomPlugins`、`RushHushPluginBridge` 消息信封）保持平台无关，确保后续补齐其它端时无需破坏既有插件包或服务端协议。

---

## 2. Server 与 Desktop 协同架构

```mermaid
flowchart TB
    subgraph Desktop["rushhush-desktop (纯 Rust · iced 0.14)"]
        CORE["rushhush-core\n(cpal / DeepFilterNet3 / RNNoise / Opus / SFU / 信令)"]
        UI["主 UI 与原生渲染\n(UiSpec 控件树 / iced::Canvas / 透明游戏悬浮窗)"]
        HOST["PluginHost & Package Manager\n(.rhplugin 解包 / SHA-256 + Ed25519 / 开发者模式)"]
        WT["wasmtime 沙箱\n(WASI + Fuel/内存上限)"]
        WRY["独立停靠/弹出 wry 子窗口\n(按需创建，关闭即销毁)"]
        IPC["V1 OS IPC 总线\n(Named Pipe / UDS · 9B LE 分帧 · 256-bit Token)"]
    end

    subgraph Registry["插件库 (Plugin Registry)"]
        REG["index.json + .rhplugin\n(默认官方插件库 / 服务端自定义)"]
    end

    subgraph Server["rushhush-server (Go 1.25 · CGO_ENABLED=0)"]
        API["REST API\n(ServerInfo.pluginRegistryUrl + roomPlugins)"]
        HUB["ws.Hub\n(auth.hello + session.capabilities_update)"]
        WZ["wazero 沙箱\n(纯 Go · 零 CGO)"]
        SUP["Supervisor\n(服务端 Sidecar 托管)"]
        SFU["内嵌 Pion WebRTC SFU"]
    end

    CORE <--> HOST
    UI <--> HOST
    HOST <-->|"WASI / 声明式 UiSpec / 2D Canvas"| WT
    HOST <-->|"RushHushPluginBridge\n(postMessage + CSS Token 注入)"| WRY
    HOST <-->|"双向 EOF 清理 + ShmFrame"| IPC
    HOST -.->|"拉取索引与 .rhplugin"| REG
    Desktop <-->|"HTTPS / WSS + WebRTC"| Server
    API -.->|"按需同步 / 校验"| REG
    API <--> WZ
    HUB <--> WZ
    API <--> SUP
    HUB <--> SFU
```

### 核心设计红线

1. **实时语音零 WebView 介入**：麦克风采集、DeepFilterNet3 / RNNoise 降噪、Opus 编码与 WebRTC / EasyTier 传输 100% 运行于 `rushhush-core`，永不触碰 WebView 音频栈。
2. **Go 服务端保持单二进制 `CGO_ENABLED=0`**：服务端插件引擎选用纯 Go `wazero`，不破坏交叉编译与解压即用体验。
3. **默认零额外内存开销**：未打开 `web-extension` 自定义 UI 插件时不创建任何 `wry` WebView 实例。

---

## 3. 三类插件分层与四档 `ui.mode` 分级

### 3.1 插件类型（`kind`）职责边界

| `kind` | 运行机制 | 支持端 | 典型场景 |
| :--- | :--- | :--- | :--- |
| **`wasm`** | 单一 `.wasm` 模块：Desktop 使用 **`wasmtime`**，Server 使用纯 Go **`wazero`** | `desktop`、`server` | 聊天指令 Bot、消息过滤、房间自动化规则、Webhook、轻量面板与图表 |
| **`web-extension`** | 标准 HTML / CSS / JS 包：Desktop 按需拉起**独立停靠/弹出 `wry` WebView 子窗口**（规避 Linux Wayland 裁剪、DPI 缩放与 `iced` 弹窗 z-order 遮挡冲突），经 `RushHushPluginBridge` 与宿主通信 | `desktop`（Server 可托管静态资源并按频道声明 `roomPlugins`） | 点歌台、共享白板、战绩/小地图面板、实时翻译、自定义主题与富交互工具 |
| **`sidecar`** | 独立 OS 进程：直接继承 V1 加固 OS IPC（Named Pipe / UDS、9B LE 分帧、256-bit Token、可选 SHA-256、双向 EOF 清理、120 行日志环形缓冲）；V2 启用预留帧 `kind=7/8/9`（`MediaAudio`/`MediaVideo`/`ShmFrame`） | `desktop`（按 OS/架构）、`server`（`Supervisor`） | EasyTier P2P 与局域网联机、硬件加速录屏/屏幕共享、游戏进程识别、本地 AI 模型、LGPL-3.0 隔离 |
| **`audio-dsp`**（V2.5 预留） | 桌面端对接 MIT 开源 **CLAP** 音频插件标准（V2 先聚焦通用与自定义 UI 插件，音频 DSP 排在 V2.5 实施） | `desktop` | 变声器、参数 EQ、第三方降噪与音效器 |

### 3.2 四档 `ui.mode` 分级（默认零 WebView）

| `ui.mode` | 是否启用 WebView | 适用占比（经验） | 桌面端渲染方式 | 典型场景 |
| :--- | :---: | :---: | :--- | :--- |
| **`none`** | ❌ | ~30% | 无界面，纯事件钩子 / 消息增强 / 日志提示 | Bot、敏感词过滤、游戏状态上报 |
| **`declarative`** | ❌ | ~50% | 延续 V1 `UiSpec` JSON 组件树 + `PluginUiDrafts`，由 `iced` 原生渲染 | 音效板网格、投票卡、设置页、悬浮窗状态行 |
| **`canvas`** | ❌ | ~10% | 2D 矢量绘图指令（`iced::Canvas`）或 V2 `ShmFrame` 共享内存纹理 | 延迟折线图、音频频谱、P2P 拓扑图、屏幕共享预览 |
| **`webview`** | ✅ **按需挂载** | ~10% | 独立停靠/弹出 `wry` 子窗口，关闭即销毁 | 共享白板、复杂音乐点歌台、战绩详情面板 |

### 3.3 `apiVersion: 2` `manifest.json` 示例

> 完全向后兼容 V1：`apiVersion: 1` 的清单默认视为 `kind: "sidecar"`、`platforms: ["desktop"]`，现有 `rushhush.easytier` 无需立即重写（映射规则见 [`plugin-package-and-registry.md`](./plugin-package-and-registry.md) §5）。以下示例均由 [`plugin-manifest-v2.schema.json`](./schemas/plugin-manifest-v2.schema.json) 约束，并有对应校验样例位于 [`fixtures/plugin-v2/manifest-v2/valid/`](./fixtures/plugin-v2/manifest-v2/valid/)。

#### 示例 1：`wasm`（Server + Desktop 通用逻辑插件）

```json
{
  "id": "community.room-bot",
  "name": "房间指令机器人",
  "version": "0.1.0",
  "apiVersion": 2,
  "kind": "wasm",
  "platforms": ["server", "desktop"],
  "entrypoint": "plugin.wasm",
  "ui": {
    "mode": "declarative",
    "slots": ["SettingsPluginPanel"]
  },
  "permissions": ["message.read", "message.send", "storage.kv", "ui.slots"]
}
```

#### 示例 2：`web-extension`（Desktop 独立 `wry` 窗口自定义 UI）

```json
{
  "id": "community.soundboard",
  "name": "Soundboard 音效台",
  "version": "0.1.0",
  "apiVersion": 2,
  "kind": "web-extension",
  "platforms": ["desktop"],
  "ui": {
    "mode": "webview",
    "entry": "ui/index.html",
    "slots": ["VoiceDockAction", "StandaloneWindow"]
  },
  "permissions": ["voice.state", "channel.read", "storage.kv", "ui.slots"]
}
```

#### 示例 3：`sidecar`（Desktop 特权插件，延续 V1）

```json
{
  "id": "rushhush.easytier",
  "name": "EasyTier P2P 与局域网联机",
  "version": "0.2.0",
  "apiVersion": 2,
  "kind": "sidecar",
  "platforms": ["desktop"],
  "entrypoints": {
    "windows-x86_64": "rushhush-plugin-easytier.exe",
    "windows-aarch64": "rushhush-plugin-easytier.exe",
    "linux-x86_64": "rushhush-plugin-easytier",
    "macos-aarch64": "rushhush-plugin-easytier",
    "macos-x86_64": "rushhush-plugin-easytier"
  },
  "capabilities": ["mesh.easytier", "game.lan"],
  "fallback": {
    "missingBehavior": "degrade",
    "degradeTo": "sfu"
  },
  "ui": {
    "mode": "declarative",
    "slots": ["SettingsPluginPanel", "VoiceDockAction", "OverlayBadge"]
  },
  "permissions": ["ipc.control", "net.local_loopback", "ui.slots"]
}
```

---

## 4. 房间级插件声明（`roomPlugins`）与安全信任模型

### 4.1 频道级 `roomPlugins` 机制

> **规范性细节**：`RoomPlugin` 字段、服务端校验与错误码、REST / WS 下发、客户端解析流程、信任确认对话框字段与重新确认触发条件见 [`plugin-bridge-sdk.md`](./plugin-bridge-sdk.md) §8–§9；机器可读 Schema 为 [`schemas/plugin-room-plugins.schema.json`](./schemas/plugin-room-plugins.schema.json)，REST 定义为 [`openapi.yaml`](./openapi.yaml) `RoomPlugin`。

- 服务端可在频道元数据中附带 `roomPlugins` 声明列表（`Channel.roomPlugins`，每频道 `<= 8` 项，`{ id, kind, version, permissions?, keyId?, downloadUrl?, sha256?, size?, note? }`），指定该频道推荐/启用的插件（**仅限沙箱 `web-extension`**，禁止服务端静默下发 `sidecar` 或任意可执行文件；其它 `kind` 由服务端以 `400 PLUGIN_ROOM_KIND_FORBIDDEN` 拒绝，客户端亦忽略）。
- 客户端仅在用户点击后才下载房间插件，并按 [`plugin-package-and-registry.md`](./plugin-package-and-registry.md) §4.5 完整验签；已验签清单与声明不一致 → `PLUGIN_ROOM_DECLARATION_MISMATCH`。
- 桌面端首次打开某 `roomPlugins` 插件时，**必须弹出信任与权限确认对话框**（展示插件来源服务器、插件 `id` / 版本、签名校验状态、请求权限列表），用户明确同意后才拉起 `wry` 沙箱窗口；绝不静默自动执行。权限升级、签名公钥变化、签名状态降级或包来源变化时**重新确认**。

### 4.2 三层运行时沙箱与最小权限

- **显式权限白名单**：`voice.state`、`channel.read`、`message.read`、`message.send`、`storage.kv`、`ui.slots`、`net.http`、`ipc.control`、`net.local_loopback`（后两项为 `sidecar` 专属，不向 `web-extension` 暴露；Bridge 方法与权限的 1:1 映射见 [`plugin-bridge-sdk.md`](./plugin-bridge-sdk.md) §4.1）。
- **`wasm` 沙箱（`wasmtime` / `wazero`）**：默认关闭文件系统与网络访问，仅通过受控宿主导入函数暴露已授权能力；配置指令燃料（Fuel）与内存上限，防止死循环或 OOM 拖垮宿主。
- **`web-extension` 沙箱（`wry`）**：独立本地自定义协议源 + 严格 CSP 策略，禁止直接访问文件系统、OS 命令与麦克风/摄像头；通过统一 `RushHushPluginBridge`（`postMessage` + 请求 ID）通信，宿主向容器注入石墨灰暗黑主题 CSS Variables（信封、方法/事件目录、`--rh-*` 变量表、CSP 基线与宿主侧强制规则见 [`plugin-bridge-sdk.md`](./plugin-bridge-sdk.md) §2–§7）。
- **`sidecar` 隔离**：完整延续 V1 规范（256-bit 随机令牌首帧鉴权、SHA-256 摘要校验、双向 `EOF` 进程清理、120 行有界日志环形缓冲）。

---

## 5. 插件库（Plugin Registry）、`.rhplugin` 分发与 Ed25519 签名信任链

### 5.1 服务端指定插件库与默认官方源

- **默认官方插件库**：`https://rushhush.github.io/rushhush-plugins/index.json`（客户端与服务端内置默认值，零配置开箱可用）。
- **服务端配置与下发**：
  - 静态配置（`config.yaml`）：新增 `plugins.registry_url`、`plugins.trusted_public_keys`（可选 Ed25519 公钥列表）、`plugins.allow_official_fallback`（自定义源不可用时是否允许回退官方源，默认 `false`）。
  - 运行期管理（`/admin/settings`）：管理员可通过 `pluginRegistryUrl` / `pluginTrustedKeys` 动态修改。
  - 客户端发现（`GET /api/v1/server/info`）：响应中下发可选字段 `pluginRegistryUrl` 与 `pluginTrustedKeys`。
- **客户端解析优先级**：
  1. 当前连接服务端 `ServerInfo.pluginRegistryUrl`（若非空）；
  2. 内置官方插件库默认地址（`https://rushhush.github.io/rushhush-plugins/index.json`）。
- **客户端安全与交互约束**：
  - 「设置 → 插件管理」明确展示当前生效的插件库来源徽标：**`官方插件库`** 或 **`服务器自定义插件库 (<host>)`**；
  - 索引缓存按插件库 URL / 实例隔离，切换服务器后自动刷新列表而不串缓存；
  - 远端自定义插件库强制要求 **`https://`**（仅 `localhost` / 局域网私有 IP 或开启「开发者模式」时允许 `http://`）；
  - 服务端下发了非官方 `pluginTrustedKeys` 时，客户端**首次使用前必须弹出用户确认框**，绝不静默添加受信任公钥。
- **`index.json` 索引契约**（完整字段、语义规则与官方库发布流程见 [`plugin-package-and-registry.md`](./plugin-package-and-registry.md) §6–§7，机器可读 Schema 为 [`schemas/plugin-registry-index.schema.json`](./schemas/plugin-registry-index.schema.json)）：
  ```json
  {
    "schemaVersion": 1,
    "registryName": "RushHush Official Plugins",
    "updatedAt": "2026-12-23T12:00:00Z",
    "plugins": [
      {
        "id": "community.soundboard",
        "name": "Soundboard 音效台",
        "version": "0.1.0",
        "apiVersion": 2,
        "kind": "web-extension",
        "platforms": ["desktop"],
        "summary": "自定义快捷音效板面板",
        "downloadUrl": "https://rushhush.github.io/rushhush-plugins/plugins/community.soundboard/0.1.0/community.soundboard-0.1.0.rhplugin",
        "sha256": "<64-hex-sha256 of the whole .rhplugin>",
        "size": 48213,
        "keyId": "sha256:<64-hex fingerprint of the signing public key>",
        "minDesktopVersion": "0.2.0",
        "minServerVersion": "0.2.0"
      }
    ]
  }
  ```
  - `sha256` / `size` 针对**整个 `.rhplugin` 文件**，在解析归档之前先比对；`downloadUrl` 可为绝对 `http(s)` URL 或相对 `index.json` 的引用；`(id, version)` 唯一；`keyId` 供安装前预判是否受信。
  - 官方库 `rushhush-plugins` 的目录结构与发布校验（Schema → 验签 → 不可变性 → 索引一致性 → 权限审阅）见规范 §7。

### 5.2 `.rhplugin` 打包格式与 Ed25519 签名信任链

> **冻结契约**：本节为概要，规范性细节（ZIP 安全规则、`manifest.json` v2 Schema、规范化 JSON、签名输入、验证流程与错误码）以 [`plugin-package-and-registry.md`](./plugin-package-and-registry.md) 与 [`schemas/`](./schemas/) 为准。

- **统一打包格式**：`.rhplugin`（标准 zip 归档，无加密，`Stored` / `Deflate`）：
  ```text
  my-plugin.rhplugin
  ├── manifest.json       # 元数据、apiVersion、kind、platforms、ui、permissions、capabilities、fallback
  ├── hashes.json         # 除 hashes.json / signature.json 外全部文件的 SHA-256 + 大小
  ├── signature.json      # Ed25519 keyId / publicKey / signedAt / signature
  ├── plugin.wasm         # (kind=wasm)
  └── ui/index.html       # (kind=web-extension)
  ```
- **签名**：`Ed25519(message)`，`message = "RushHush-Plugin-Signature-v1\n" ‖ JCS({hashes, keyId, manifest, signedAt})`；`JCS` 为 RFC 8785 规范化 JSON 的整数子集（键按 UTF-16 码元序、无空白、仅整数）；`keyId = "sha256:" + hex(SHA-256(32 字节公钥))`。
- **校验策略（安装/加载）**：整包 SHA-256（来自插件库时）→ ZIP 安全检查 → 清单 / `hashes.json` / `signature.json` Schema → 吊销与受信公钥检查（官方内置公钥或用户已确认的自定义源公钥）→ **严格** Ed25519 验签（拒绝 `S ≥ L`）→ 文件集合与逐文件 SHA-256 → 平台 / 版本 / 索引一致性。任一步失败即拒绝，且不落盘、不执行。
- **错误码**：`PLUGIN_PACKAGE_*`、`PLUGIN_MANIFEST_INVALID`、`PLUGIN_HASH*`、`PLUGIN_SIGNATURE_*`、`PLUGIN_REGISTRY_*` 等，见 [`error-codes.md`](./error-codes.md)。
- **开发者模式**：
  - 默认拒绝未签名、验签失败或公钥未受信的插件；
  - 桌面端「设置 → 插件管理」提供显式 **「开发者模式」** 开关，开启后仅放宽 **未签名**（`signatureStatus = unsigned`）与 **公钥未受信但签名有效**（`untrusted`），并在插件卡片上持续显示醒目风险徽标；**签名无效、摘要不符、公钥已吊销、ZIP 不安全**在开发者模式下仍然拒绝。
- **V1 兼容**：`apiVersion: 1` 目录式 `sidecar` 清单无需修改，按规范 §5 归一化为 V2 视图；目录式 V1 插件不走 `.rhplugin` 签名链路。

---

## 6. Server & Desktop 分阶段实施路线图

| 阶段 | 范围 | 主要产出 | 验收重点 |
| :--- | :--- | :--- | :--- |
| **Phase 2A** | **底座、插件库、包管理与 Wasm** | 整理 `rushhush-core` workspace 边界；Server 支持 `plugins.registry_url`（默认官方源）并经 `ServerInfo` / `/admin/settings` 下发；Desktop 按源拉取并缓存 `index.json`、`.rhplugin` 解包 + SHA-256 / `Ed25519` 验签 + 开发者模式开关；Desktop 接入 `wasmtime`、Server 接入零 CGO `wazero`（支持 `none` / `declarative`）。 | `CGO_ENABLED=0` 单二进制构建不变；服务端自定义源覆盖默认官方源、缓存按源隔离；Wasm 插件热装/热卸/超限熔断通过单测；未签名插件默认拦截。 |
| **Phase 2B** | **自定义 UI 与房间插件** | Desktop 按需独立停靠/弹出 `wry` WebView 子窗口 + `RushHushPluginBridge` JS SDK + 主题 CSS Token 注入；Server 支持频道 `roomPlugins` 声明，Desktop 实现首次打开信任与权限确认框（契约：[`plugin-bridge-sdk.md`](./plugin-bridge-sdk.md)）。 | 关闭子窗口后内存完全回收；无 Wayland/DPI/z-order 遮挡；拒绝确认时插件绝不执行。 |
| **Phase 2C** | **高吞吐媒体与 V2.5 DSP** | 启用 V1 预留帧 `kind=7/8/9`（`ShmFrame` + `TextureCanvas` + 屏幕共享 Sidecar 插件 + SFU 多轨转发）；V2.5 评估接入桌面端 MIT 开源 **CLAP** `audio-dsp`。 | 屏幕共享帧率稳定且不影响实时语音线程；CLAP 热拔插崩溃隔离边界明确。 |

> **后续阶段说明**：待 Phase 2A / 2B 在 Server 与 Desktop 稳定落地后，再按 [`plugin-v2-cross-platform-draft.md`](./plugin-v2-cross-platform-draft.md) 补齐其它客户端平台的能力。
