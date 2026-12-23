# RushHush 跨平台多端与三类分层插件架构规范（V2 Draft）

> **状态：`Draft`（8 项核心架构选型已拍板，待后续细化 API 契约与分期实施）** — 本文档记录 V2 跨平台与插件化演进架构，**不替代**已定稿的 V1 规范 [`plugin-architecture.md`](./plugin-architecture.md)。

---

## 1. 设计目标与全平台硬约束

### 1.1 目标矩阵

覆盖 **Windows / macOS / Linux / Web / Android / iOS** 六大客户端平台以及 **Go 服务端**，在以下四个硬约束之间取得工程平衡：

1. **开源与无闭源依赖绑定**：所有核心框架与插件运行时优先采用 MIT / Apache-2.0 / BSD 等宽松协议，LGPL-3.0 组件（如 EasyTier）保持独立进程或动态库隔离。
2. **低延迟、高性能实时语音**：语音采集、降噪、编码与传输绝不受 UI 或插件阻塞。
3. **跨平台真热拔插**：插件开发者可根据能力需求声明支持平台，无需为所有轻量插件维护 5~6 份平台二进制。
4. **插件支持自由自定义 UI**：突破纯 JSON 声明式控件表达力上限，允许第三方插件构建任意交互界面（点歌台、共享白板、战绩/拓扑图表、自定义面板等）。

### 1.2 移动端 OS 硬红线（决定架构边界）

将 Android / iOS 纳入目标后，必须遵守以下操作系统级限制：

| 硬红线 | 平台约束说明 | 对插件架构的直接影响 |
| :--- | :--- | :--- |
| **禁止外置 `exec` 二进制** | iOS 沙箱严禁 `fork/exec` 与热下载原生机器码（App Store 2.5.2）；Android 10+ SELinux 同样禁止从应用数据目录执行外部二进制。 | 桌面端 `rushhush-plugin-easytier` Sidecar 无法在移动端运行；移动端 EasyTier 只能以 Rust 静态/动态库内嵌，并经 `VpnService` / `NEPacketTunnelProvider` 托管。 |
| **iOS 禁止第三方动态 JIT** | 默认启用 JIT 编译的 `wasmtime` 无法在 iOS 运行。 | 跨全端（含 iOS）热拔插逻辑插件必须选用 **纯解释型 Wasm（如 `wasmi`）** 或 **嵌入式 JS 引擎（QuickJS / JavaScriptCore）**。 |
| **合规动态自定义 UI 载体** | 编译型原生 UI 框架（`iced`、`GPUI`、Flutter AOT）均无法热加载第三方编译好的任意 UI 代码。 | 约 80%–90% 常规插件可走 **零 WebView**（`none` / `declarative` / `canvas` + 脚本/数据驱动）；**标准 Web（HTML / CSS / JS）沙箱 WebView / `iframe`** 仅作兜底逃生舱，按需挂载承接 ~10% 自由自定义 UI 插件。 |

> **移动端热拔插边界**：除极少数需要 OS 特权/原生驱动的组件（如 EasyTier TUN、硬件编码器）外，移动端**绝大多数插件均可实现运行期热下载、热加载、热停用与热卸载**，无需重启 App 或重新发版——前提是载体为沙箱内解释执行的脚本或数据包，而非原生机器码（`.so` / `.dylib` / 可执行文件）。

---

## 2. 共享原生核心层（`rushhush-core`）

无论上层主 UI 壳最终选择哪种组合，**实时语音与底层核心统一收口进同一个 Rust Crate（`rushhush-core`）**：

- **音频 I/O**：Desktop 走 `cpal`（WASAPI / CoreAudio / ALSA），Mobile 走 Oboe / CoreAudio（或 `cpal` + 平台音频焦点桥接）。
- **端侧 DSP**：DeepFilterNet3、RNNoise、高通滤波、VAD 门限、多麦位混音。
- **编解码与媒体传输**：Opus（`mousiki` / libopus）四档音质、Pion 兼容 WebRTC SFU 客户端、P2P 桥接。
- **信令与状态机**：REST 客户端、WS 信令、重连恢复、动态 `capabilities` 协商。
- **EasyTier 适配层（平台条件编译）**：
  - Desktop：通过 V1 Sidecar IPC 托管外置 `rushhush-plugin-easytier`（或内置兜底）；
  - Mobile：通过 FFI 接入 `VpnService`（Android）/ `NetworkExtension`（iOS）。

> **关键原则**：**实时语音链路永不触碰浏览器 `getUserMedia` 或 WebView 音频栈**（纯 Web 客户端除外）。即使桌面壳引入 WebView 或 Electron/CEF 渲染 UI 与插件，麦克风采集、降噪和推拉流仍 100% 跑在 Rust 原生层，彻底杜绝系统 WebView 权限弹窗与音频兼容差异。

---

## 3. 多端 UI 架构分工（已拍板：候选 B）

### 3.1 排除的极端路线

- **排除“移动端双原生（SwiftUI + Jetpack Compose）”**：核心音频与信令已在 Rust 中，为相对薄的移动端 UI 维护两套原生代码与两套插件容器，对开源/小团队极易造成双端进度长期割裂。
- **排除“六端强行塞进同一套 UI”**：桌面端强调三栏工作区、多窗口透明穿透游戏悬浮窗与全局热键；移动端强调单列手势、锁屏后台保活、听筒/蓝牙路由与系统 VPN 授权。硬合一会堆满分支判断且两边体验都打折。

### 3.2 候选方案对比与最终选型

| 维度 | 候选 A（未选：桌面与 Web 合并，移动独立） | **候选 B（✅ 已选定：保留纯 Rust 桌面优势，零推倒现状）** |
| :--- | :--- | :--- |
| **核心层** | `rushhush-core`（Rust） | **`rushhush-core`（Rust）** |
| **桌面端 UI** | React / TypeScript（Electron / CEF 或 Tauri v2） | **保留 `iced 0.14` 纯 Rust**（原生多窗口、透明穿透游戏悬浮窗、全局热键）+ **按需独立停靠/弹出 `wry` 沙箱 WebView 子窗口** |
| **Web / Admin UI** | 与桌面端共用 React / TS | **保留轻量 React**（免安装链接即聊 + `/admin`） |
| **移动端 UI** | 1 套 Flutter（Android + iOS） | **1 套 Flutter**（Android + iOS，经 **`flutter_rust_bridge`** 桥接 `rushhush-core`） |
| **主 UI 维护套数** | 2 套（React + Flutter） | **2.5 套**（`iced` + 轻量 React + Flutter） |
| **自定义 UI 插件体验** | ★★★★★ 与主界面同源 Web 技术栈 | ★★★★☆ 轻插件走原生 `UiSpec`（零开销），复杂 UI 插件按需挂独立 `wry` 沙箱 WebView 子窗口（未打开时零 WebView 内存） |
| **内存与体量** | 桌面端约 150~250 MB（Electron/CEF）或 60~120 MB（Tauri v2，有系统 WebView 差异） | **桌面日常约 30~60 MB，透明悬浮窗稳定性最好** |
| **改造成本** | 中（复用现有 `rushhush-web` React 代码） | **小（现有 `iced` 与 V1 Sidecar 平滑演进）** |

> **未选备选说明（Flutter 统桌面 + 移动）**：虽然也是 2 套 UI，但在 Flutter 桌面端复刻 `iced` 已落地的跨平台透明点击穿透多窗口游戏悬浮窗与全局热键成本较高，因此不作为主路线。

> **移动端 Rust 桥接已拍板**：采用 **`flutter_rust_bridge`**，以获得与 Flutter/Dart 异步 `Stream` 最顺滑的集成体验。

---

## 4. 三类分层热拔插插件模型（`kind` + `platforms`）

不强求单一机制通吃所有场景，而是按能力量级将插件划分为 **3 种明确 `kind`**，由开发者在 `manifest.json` 中显式声明支持的 `platforms`。

```mermaid
flowchart TB
    subgraph Host["各端宿主 (Desktop / Mobile / Web / Server)"]
        CORE["rushhush-core (Rust) / Go Server"]
        PH["PluginHost & Registry\n(按 kind 与 platforms 过滤加载与降级)"]
        UI["主 UI 壳\n(原生 UiSpec 渲染器 + 沙箱 WebView / iframe 容器)"]
    end

    subgraph T1["Tier 1: web-extension (自由自定义 UI)"]
        WE["HTML / CSS / JS 包\n(统一 RushHushPluginBridge SDK)"]
    end

    subgraph T2["Tier 2: js / wasm (双轨逻辑插件)"]
        JS["JS 脚本包\n(Mobile: iOS JSC / Android QuickJS)"]
        WM["单一 .wasm 包\n(Desktop: wasmtime / Server: wazero)"]
    end

    subgraph T3["Tier 3: sidecar (桌面/服务端特权进程)"]
        SC["独立 OS 进程\n(复用 V1 OS IPC + 9B 帧 + ShmFrame)"]
    end

    PH <-->|"独立停靠 wry 窗口 / iframe\npostMessage + CSS Token 注入"| WE
    PH <-->|"隔离 JS Context (2.5.2 合规)\n无头逻辑或声明式 UiSpec"| JS
    PH <-->|"WASI 能力沙箱\n无头逻辑或声明式 UiSpec"| WM
    PH <-->|"Named Pipe / UDS\n256-bit Token + 双向 EOF 清理"| SC
    CORE <--> PH
    UI <--> PH
```

### 4.1 三类插件职责边界（+ V2.5 预留 `audio-dsp`）

| `kind` | 运行机制 | UI 表达能力 | 支持平台 | 典型场景 |
| :--- | :--- | :--- | :--- | :--- |
| **`web-extension`** | JS/TS 逻辑 + 标准 Web UI（HTML/CSS/JS），桌面端使用**独立停靠/弹出 `wry` WebView 子窗口**，移动端用沙箱 WebView，Web 用 `iframe` | **完全自由自定义 UI**（任意布局、Canvas、图表、富交互面板、社区主题），经 `RushHushPluginBridge` 调用宿主 API | `desktop`、`web`、`mobile`（**一份包通吃六端，iOS 合规**） | 点歌台、共享白板、战绩/小地图面板、实时翻译、投票抽签 |
| **`js` / `wasm`**（双轨逻辑） | **移动端/全端脚本**：官方采用 JS（iOS 系统 `JavaScriptCore` / Android `QuickJS`，100% 合规 2.5.2）；**桌面与服务端**：额外支持单一 `.wasm`（Desktop: `wasmtime` / Server: 纯 Go 零 CGO `wazero`） | 无头逻辑，或配合 V1 **声明式 `UiSpec`**（宿主原生渲染，零 WebView 开销） | `server`、`desktop`、`mobile`、`web` | 聊天机器人指令、消息过滤、自动化房间规则、Webhook、轻量触发器 |
| **`sidecar`** | 独立 OS 进程（直接继承 V1 规范的 Named Pipe/UDS、9B LE 分帧、256-bit Token、`ShmFrame`） | 声明式 `UiSpec` + 共享内存画布 `TextureCanvas`（或配合 `web-extension` 前端） | `desktop`（按 OS/架构）或 `server`（**移动端与 Web 自动隐藏/降级**） | EasyTier 组网与局域网联机、硬件加速录屏、游戏进程识别、本地大模型、LGPL 隔离组件 |
| **`audio-dsp`**（V2.5 预留） | 桌面端对接 MIT 开源 **CLAP** 标准；跨端预留无锁 Wasm SIMD（**V2 暂不实施，先聚焦通用与自定义 UI 插件**） | 可选宿主参数面板 / 插件自带 UI | `desktop`（优先）、`mobile`（后期评估） | 变声器、参数 EQ、第三方降噪与音效器 |

> **桌面 `iced` 挂载 `web-extension` 已拍板**：采用**独立停靠/弹出 OS 子窗口（`wry` WebView）**，彻底规避 Linux Wayland 裁剪、DPI 缩放与 `iced` 弹出层 z-order 遮挡冲突。

> **服务端房间级插件推送已拍板**：允许服务端按频道下发“房间插件声明”（如 `roomPlugins`），**仅限沙箱 `web-extension`**；客户端首次打开时**必须弹出信任与权限确认框**，绝不静默自动执行。

### 4.2 V2 `manifest.json` 草案示例

> 以下为草案结构（`apiVersion: 2`），仍保留对 V1 `apiVersion: 1` `sidecar` 清单的向后兼容。

#### 示例 1：`web-extension`（跨六端自定义 UI 插件）

```json
{
  "id": "community.soundboard",
  "name": "Soundboard 音效台",
  "version": "0.1.0",
  "apiVersion": 2,
  "kind": "web-extension",
  "platforms": ["desktop", "web", "mobile"],
  "ui": {
    "mode": "webview",
    "entry": "ui/index.html",
    "slots": ["WorkspaceCustomTab", "VoiceDockAction"]
  },
  "permissions": ["voice.state", "channel.read", "storage.kv", "ui.slots"]
}
```

#### 示例 2：`wasm`（跨端与服务端逻辑插件）

```json
{
  "id": "community.room-bot",
  "name": "房间指令机器人",
  "version": "0.1.0",
  "apiVersion": 2,
  "kind": "wasm",
  "platforms": ["server", "desktop", "mobile", "web"],
  "entrypoint": "plugin.wasm",
  "ui": {
    "mode": "declarative",
    "slots": ["SettingsPluginPanel"]
  },
  "permissions": ["message.read", "message.send", "storage.kv"]
}
```

#### 示例 3：`sidecar`（桌面端特权插件，延续 V1）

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

### 4.3 多端加载与优雅降级矩阵

| 插件 `kind` | Desktop | Mobile (Android / iOS) | Web / PWA | Server (Go) |
| :--- | :--- | :--- | :--- | :--- |
| **`web-extension`** | ✅ **独立停靠/弹出 `wry` WebView 子窗口** | ✅ 沙箱 WebView 页 / 底部抽屉 | ✅ 沙箱 `iframe` | ⚪ 托管静态资源并按频道声明 `roomPlugins`（客户端首开弹窗确认） |
| **`js`** | ✅ `rquickjs` / 内置 JS（可选） | ✅ **iOS `JavaScriptCore` / Android `QuickJS`**（2.5.2 合规） | ✅ 浏览器 Worker | ⚪ 可选（服务端优先推荐 `wasm`） |
| **`wasm`** | ✅ `wasmtime` | ❌ 官方不作为 App Store 主力（仅开源自签可选 `wasmi`） | ✅ 浏览器原生 WebAssembly Worker | ✅ **`wazero`（纯 Go，零 CGO）** |
| **`sidecar`** | ✅ V1 OS IPC 托管 | ❌ 忽略加载，走两阶段内置模块 / Companion APK 或 `sfu` 降级 | ❌ 忽略加载，自动回退 `sfu` | ✅ `Supervisor` 托管（独立运维策略） |

### 4.4 四档 `ui.mode` 分级（默认零 WebView，WebView 仅作兜底）

插件不必强行使用 WebView。通过 `ui.mode` 明确分为 4 档，默认优先走原生无 WebView 路径：

| `ui.mode` | 是否需要 WebView | 适用占比（经验） | 渲染方式与特点 | 典型插件 |
| :--- | :---: | :---: | :--- | :--- |
| **`none`**（纯逻辑无头） | ❌ 不需要 | ~30% | 零界面，纯靠事件钩子 / 消息增强 / 宿主内置提示交互（Wasm 或轻量 JS 运行）。 | 聊天指令 Bot、消息自动翻译、敏感词过滤、游戏状态上报、房间自动化 |
| **`declarative`**（声明式原生 UI） | ❌ 不需要 | ~50% | 输出结构化组件树（延续 V1 `UiSpec` / Flutter `rfw`），由各端宿主渲染为真正的原生控件（`iced` / Flutter / React）。 | 音效板网格、投票卡片、排行榜、插件设置页、快捷工具栏、悬浮窗信息行 |
| **`canvas`**（原生 GPU 绘图 / `ShmFrame`） | ❌ 不需要 | ~10% | 输出轻量 2D 矢量指令由 `iced::Canvas` / Flutter `CustomPainter` 直接绘制；桌面端还可用 V2 `ShmFrame` 共享内存纹理。 | 网络延迟折线图、音频频谱、P2P 节点拓扑图、屏幕共享预览 |
| **`webview`**（沙箱 HTML/CSS/JS） | ✅ **按需挂载** | ~10% | 仅在打开该插件面板时才拉起沙箱 WebView / `iframe`，关闭即销毁；突破宿主控件库天花板。 | 共享白板、复杂音乐点歌台、战绩详情页、内置小游戏、社区富交互面板 |

### 4.5 移动端热拔插载体与 iOS App Store 2.5.2 合规性

除 EasyTier 等底层特权插件外，移动端其他插件均可运行期热装热卸，但需区分商店审核边界：

| 热拔插载体 | 热下载 & 热加载 | 热卸载（释放内存） | Android / iOS 运行 | App Store 合规性（2.5.2） |
| :--- | :---: | :---: | :--- | :--- |
| **JS 脚本**（iOS 系统 `JavaScriptCore` / Android `QuickJS`） | ✅ 独立隔离 Context | ✅ 销毁 Context 即卸载 | Android ✅ / iOS ✅ | ✅ **Apple 2.5.2 明文允许**（系统自带 JSC，不改变主定位） |
| **声明式原生 UI 数据包**（`UiSpec` JSON / Flutter `rfw`） | ✅ 下载即原生渲染（零 WebView） | ✅ 移除组件树即卸载 | Android ✅ / iOS ✅ | ✅ **完全合规**（数据驱动 UI） |
| **沙箱 WebView 插件**（HTML / CSS / JS） | ✅ 加载沙箱页 | ✅ 销毁 WebView + 删文件 | Android ✅ / iOS ✅ | ✅ **完全合规**（Mini App / Activities 同款） |
| **纯解释型 Wasm**（无 JIT 的 `wasmi`） | ✅ 字节码实例化 | ✅ `drop` 实例即回收 | Android ✅ / iOS ✅ | ⚠️ 技术可行，但非系统自带引擎，**上架 App Store 可能受 2.5.2 审核问询**（自签/开源侧载无限制） |
| **Companion Plugin APK** | ✅ 独立扩展 APK 自动发现 | ✅ 卸载扩展 APK | Android ✅ / iOS ❌ | Android 开源/F-Droid ✅；Google Play 需审核 |
| **原生二进制**（`.so` / `.dylib` / `exec`） | ❌ OS 沙箱封杀 | ❌ | Android 10+ ❌ / iOS ❌ | ❌ 严禁 |

> **App Store 选型建议**：若 `rushhush-mobile` 计划上架官方 App Store，移动端热拔插主力优先采用 **「JS（`JavaScriptCore` / `QuickJS`）+ 声明式原生 UI（`UiSpec` / `rfw`）+ 按需 `WKWebView`」**；Wasm（`wasmtime` / `wazero`）优先服务桌面端、Go 服务端及 Android/开源自签端。

### 4.6 EasyTier 跨平台插件化承载形态

业务层不写死 EasyTier，统一通过 `PluginHost` 消费 `mesh.easytier` / `game.lan` 能力；底层按 OS 合规实现：

| 平台 | EasyTier 承载形态 | 运行期按需安装/卸载 | 运行期热启停 & 能力协商 |
| :--- | :--- | :---: | :---: |
| **Desktop** | 外置 `sidecar` 进程（V1 已落地 `rushhush-plugin-easytier`） | ✅ 增删插件目录文件 | ✅ |
| **Android（开源 / GitHub Release / F-Droid）** | **两阶段演进**：阶段 1 先做**内置可开关原生插件模块**（支持编译期剔除出纯 SFU 轻量包）；阶段 2 再补 **Companion Plugin APK**（`com.rushhush.plugin.easytier`，打包 `libeasytier_ffi.so` 与 `VpnService`，经 `PackageManager` 发现 + 签名指纹校验 + Bound Service/AIDL 或本地 UDS 通信） | ✅ 阶段 2 支持真按需装卸 + LGPL-3.0 进程隔离 | ✅ |
| **Android（Google Play）** | 内置模块 或 **Play Feature Delivery**（Dynamic Feature Module） | ⚠️ 仅支持商店托管按需下发 | ✅ |
| **iOS** | **内置可启停原生插件模块**（`EasyTierFFI.framework` 承载 `--no-tun` 语音 P2P + 编译期打包的 `NEPacketTunnelProvider` NetworkExtension 承载 Game LAN TUN，经 App Group IPC 下发 `MeshTicket`） | ❌ 须随主包编译签名 | ✅（停用即触发 `session.capabilities_update` 回退 SFU） |

---

## 5. 安全沙箱、权限、分发格式与签名信任链

### 5.1 运行时沙箱与权限隔离

1. **显式权限模型**：`manifest.json` 必须声明最小权限集，宿主按用户授权过滤 API 调用：
   - 常用权限草案：`voice.state`、`channel.read`、`message.read`、`message.send`、`storage.kv`、`ui.slots`、`net.http`、`ipc.control`、`net.local_loopback`。
2. **`web-extension` 隔离**：
   - 使用独立源 / `sandbox` 属性 + 严格 CSP 策略，禁止直接访问宿主进程、文件系统、麦克风/摄像头（确需媒体能力必须经宿主权限审批与代理）。
   - 通过统一 `RushHushPluginBridge`（基于 `postMessage` + 请求 ID）通信，宿主向容器注入主题 CSS Variables（石墨灰暗黑 Token），确保第三方自定义 UI 与宿主视觉协调。
   - 来自服务端频道推送的 `roomPlugins` 声明，在客户端首次打开时**必须弹出信任与权限确认框**，禁止静默自动执行。
3. **`js` / `wasm` 隔离**：
   - 默认不授予文件系统与网络访问，仅通过受控宿主导入函数暴露授权能力；`wasm` 配置指令燃料（Fuel）/ 内存上限，防止死循环或 OOM 拖垮宿主。
4. **`sidecar` 隔离**：
   - 完整继承 V1 规范：256-bit 随机令牌首帧鉴权、可选 `sha256` 二进制校验、双向 `EOF` 进程清理与 120 行有界日志环形缓冲。

### 5.2 插件库、分发打包格式与签名信任链（已拍板）

- **服务端指定插件库与默认官方源**：客户端优先从当前连接服务端 `ServerInfo.pluginRegistryUrl`（由服务端 `plugins.registry_url` 或 `/admin/settings` 配置）拉取 `index.json` 与插件包；服务端未指定时默认使用官方插件库 **`https://rushhush.github.io/rushhush-plugins/index.json`**。缓存按插件库源隔离，自定义非官方 `pluginTrustedKeys` 首次使用须经用户明确确认。
- **统一打包格式**：`.rhplugin`（本质为标准 zip 归档，根目录含 `manifest.json`、`hashes.json`、`signature.json` 与资源文件）。
- **完整性与签名校验**：校验包内文件级 **SHA-256 摘要** + **`Ed25519` 清单签名**。
- **开发者模式豁免**：默认拦截未签名或验签失败的插件；允许用户显式开启 **「开发者模式」** 加载未签名本地插件（界面需展示醒目风险提示）。

---

## 6. 与 V1 规范的兼容演进路线

- **100% 兼容 V1 Sidecar**：`apiVersion: 1` 的清单默认视为 `kind: "sidecar"`、`platforms: ["desktop"]`，`rushhush.easytier` 无需立即改写。
- **复用 V1 声明式 `UiSpec`**：`wasm` 与 `sidecar` 均可继续输出 V1 `UiSpec` 节点树与 `PluginUiDrafts` 乐观草稿态。
- **复用 V1 动态能力协商**：当某插件因平台不支持、被停用或崩溃而移除能力时，继续经 `auth.hello`、`POST /channels/{id}/join` 与 WS `session.capabilities_update` 自动触发服务端重评与 `transport.switch` 降级。
- **不破坏 Go 服务端单二进制**：服务端引入 `wazero` 后仍保持 `CGO_ENABLED=0`，不破坏交叉编译与解压即用体验。

---

## 7. 已拍板决策清单（8/8 完成，待细化接口契约）

全部 8 项核心架构待决事项已完成决策：

- [x] **主 UI 壳选型**：**候选 B** — 保留纯 Rust `iced 0.14` 桌面端（低内存 + 透明穿透悬浮窗）+ 轻量 React Web + Flutter 移动端（共享 `rushhush-core`）。
- [x] **桌面 `iced` 模式下 `web-extension` 的挂载形态**：**独立停靠/弹出子窗口**（独立 OS 窗口承载 `wry` WebView，彻底规避 Wayland 裁剪、DPI 缩放与 `iced` 弹窗 z-order 遮挡冲突）。
- [x] **`rushhush-core` 与 Flutter 的桥接方案**：**`flutter_rust_bridge`**（与 Flutter/Dart 异步 `Stream` 集成最顺滑）。
- [x] **服务端房间级插件推送**：**允许服务端按频道下发“房间插件声明”（仅限沙箱 `web-extension`）**，客户端首次打开时强制弹出信任与权限确认框，绝不静默自动执行。
- [x] **实时音频 DSP 扩展层**：规范预留 `audio-dsp` 扩展位（桌面端对接 MIT 开源 **CLAP** 标准，跨端预留无锁 Wasm SIMD），**排在 V2.5 / 后期实施**，V2 先聚焦通用与自定义 UI 插件。
- [x] **插件分发与签名信任链**：统一 **`.rhplugin`（zip）格式 + SHA-256 文件摘要 + `Ed25519` 清单签名校验 + 自托管/社区 JSON 索引**；允许开启「开发者模式」加载未签名插件（带醒目风险提示）。
- [x] **移动端 EasyTier 集成边界**：**两阶段演进** — 移动端 V1 先做内置可开关原生插件模块（支持编译期剔除出纯 SFU 轻量包），进阶版再补 Android **Companion Plugin APK** 拆离体积、VPN 权限与 LGPL 进程隔离；iOS 采用内置模块 + `NEPacketTunnelProvider`。
- [x] **跨平台逻辑脚本运行时分工**：**双轨明确分工** — 移动端与全端脚本官方纳入 JS（iOS 系统 `JavaScriptCore` / Android `QuickJS`，100% 符合 App Store 2.5.2），桌面与 Go 服务端额外支持 Wasm（`wasmtime` / `wazero`）。
