# RushHushPluginBridge JS SDK 契约与频道级 `roomPlugins` 协议（V2 · Phase 2B）

> **状态：`Draft → Frozen for Phase 2B`** — 本文档是 [`plugin-v2-server-desktop.md`](./plugin-v2-server-desktop.md) §3.2（`ui.mode = webview`）与 §4（`roomPlugins` 与安全信任模型）的可执行细化，定义 `web-extension` 自定义 UI 插件与 `rushhush-desktop` 宿主之间的 **`RushHushPluginBridge`** 消息协议、方法/事件目录、主题 CSS Variables、严格 CSP 基线与宿主侧强制规则，以及服务端频道级 **`roomPlugins`** 的 REST / WS 契约和首次打开信任确认对话框。`.rhplugin` 包格式、权限白名单、签名验证与 `signatureStatus` 以 [`plugin-package-and-registry.md`](./plugin-package-and-registry.md)（docs#1，**冻结**）为准，本文只引用、不修改。
>
> `rushhush-server`（`roomPlugins` 存储、校验与下发）与 `rushhush-desktop`（`wry` 窗口、Bridge 宿主、信任弹窗）**必须**按本文实现。关键词 **必须 / 禁止 / 应当 / 可以** 对应 RFC 2119 的 MUST / MUST NOT / SHOULD / MAY。

| 契约 | 机器可读定义 | 样例 |
| :--- | :--- | :--- |
| Bridge 线上消息（request / response / event） | [`schemas/plugin-bridge-message.schema.json`](./schemas/plugin-bridge-message.schema.json) | [`fixtures/plugin-v2/bridge-message/`](./fixtures/plugin-v2/bridge-message/) |
| 频道 `roomPlugins` 声明 | [`schemas/plugin-room-plugins.schema.json`](./schemas/plugin-room-plugins.schema.json)；REST [`openapi.yaml`](./openapi.yaml) `RoomPlugin` | [`fixtures/plugin-v2/room-plugins/`](./fixtures/plugin-v2/room-plugins/) |
| `roomPlugins` WS 下发 | [`ws-events.md`](./ws-events.md) `session.snapshot` / `channel.created` / `channel.updated` | — |
| 错误码 | [`error-codes.md`](./error-codes.md)「插件 Bridge 与房间插件错误」 | — |

上述 Schema 与样例由 `python scripts/validate_plugin_specs.py` 在 CI 中校验，并交叉检查：方法/事件与权限一一映射、本文目录与 Schema 一致、错误码均已登记、`openapi.yaml` 的 `RoomPlugin` 与 JSON Schema 逐字段一致。

---

## 1. 术语

| 术语 | 含义 |
| :--- | :--- |
| **宿主（Host）** | `rushhush-desktop` 的 `PluginHost`：负责 `.rhplugin` 验证、`wry` 窗口、Bridge 分发与权限裁决 |
| **插件窗口** | 为一个已验证的 `kind: web-extension` 插件按需创建的独立停靠/弹出 `wry` WebView 子窗口；一个插件同一时刻最多一个窗口 |
| **授权集合（granted）** | 用户在信任确认对话框（§9）中批准的权限集合，等于已签名 `manifest.json` 的 `permissions` 中 Bridge 可暴露的部分；Phase 2B 为**全有或全无**，不支持部分授权 |
| **上下文频道** | Bridge 中 `channel.*` / `message.*` 作用的频道：`roomPlugins` 启动时固定为声明该插件的频道；用户自行启动时为用户当前查看的频道（切换时推送 `channel.currentChanged`） |
| **启动来源** | `user`（从「插件管理」或扩展槽位打开已安装插件）或 `roomPlugin`（从频道 `roomPlugins` 声明打开） |

---

## 2. 运行环境：`wry` 窗口与传输绑定

### 2.1 窗口生命周期

1. **按需创建**：只有用户显式打开（点击槽位入口、插件卡片或频道插件条目）时才创建 WebView；未打开任何 `web-extension` 时进程内**不得**存在 WebView 实例（沿用 `plugin-v2-server-desktop.md` 核心红线 3）。
2. **关闭即销毁**：关闭窗口时宿主先推送 `bridge.closing`，等待至多 `1s` 后销毁 WebView，取消全部未完成请求（不再发送响应），释放该窗口的全部宿主侧状态。
3. **无持久浏览器状态**：每个窗口使用无痕 / 临时数据目录（如 `wry` 的 incognito 模式），`localStorage` / `IndexedDB` / Cookie / Cache 不跨窗口保留；插件需要持久化时**必须**使用 `storage.kv`（§4.6）。
4. **加载前复验**：打开前宿主**应当**按安装目录内 `hashes.json` 复验 `ui/` 载荷（docs#1 §4.5「加载期复验」），任一文件不符 → `PLUGIN_HASH_MISMATCH`，不创建窗口。

### 2.2 插件源（Origin）与资源服务

- 每个插件使用独立的自定义协议源，主机名为 `p` + `hex_lower(SHA-256(UTF-8 plugin id))` 的前 32 个字符（下文记作 `<h>`）：
  - macOS / Linux：`rhplugin://<h>/`
  - Windows（WebView2 将自定义协议映射为 HTTP(S) 主机；宿主**必须**启用 `use_https_scheme(true)` 以提供 Secure Context）：`https://rhplugin.<h>/`
- 入口页为 `manifest.ui.entry`（如 `ui/index.html`），宿主以 `<origin>/<ui.entry>` 加载。
- 自定义协议处理器**只**提供已安装版本 `hashes.json` 中登记的文件：路径按 docs#1 §2.2 规则规范化后精确匹配，不存在 → `404`；**禁止**回退到目录列表或读取安装目录之外的任何文件；`hashes.json`、`signature.json`、`manifest.json` 不对页面提供（返回 `404`）。
- 每个响应（含 HTML、SVG、JS/Worker 脚本与其余资源）**必须**带：`Content-Security-Policy`（§2.4，防止直接导航到 `.svg` 或启动 Worker 绕过策略）、`X-Content-Type-Options: nosniff`、`Cross-Origin-Opener-Policy: same-origin`、`Referrer-Policy: no-referrer`、`Cache-Control: no-store`；`Content-Type` 按扩展名白名单（`html` `js` `mjs` `css` `json` `png` `jpg` `jpeg` `gif` `webp` `svg` `ico` `woff` `woff2` `ttf` `otf` `wasm` `mp3` `ogg` `wav` `webm` `mp4` `txt`）映射，白名单外返回 `application/octet-stream`。

### 2.3 传输绑定（平台无关信封 + Desktop 绑定）

Bridge 信封（§3）与传输无关，便于后续 Web（`iframe` + `window.postMessage`）与移动端 WebView 复用。Desktop `wry` 绑定如下：

| 方向 | 机制 |
| :--- | :--- |
| 插件 → 宿主 | 宿主注入的 SDK 调用 `window.ipc.postMessage(<JSON 文本>)`（`wry` IPC handler）；页面脚本**不应**直接调用，统一经 SDK |
| 宿主 → 插件 | 宿主 `evaluate_script` 调用 SDK 内部接收函数，参数为 JSON 字符串字面量（`serde_json` 序列化后再作为 JS 字符串字面量转义，**禁止**拼接未转义文本） |
| SDK 注入 | 宿主以「初始化脚本」（如 `wry` `with_initialization_script`）在任何页面脚本之前注入 SDK，定义只读、不可重定义的 `window.RushHushPluginBridge`（`Object.freeze` + `configurable: false`） |

页面脚本可以伪造「宿主 → 插件」消息欺骗自身，但无法越权：一切权限裁决都在宿主侧完成（§7）。

### 2.4 严格 CSP 基线

宿主自定义协议处理器为每个响应下发以下 `Content-Security-Policy` 响应头（**必须**逐字使用，后续仅允许收紧）。插件在 HTML 中用 `<meta http-equiv="Content-Security-Policy">` 只能进一步收紧，无法放宽。

```text
default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; media-src 'self' blob:; connect-src 'self'; worker-src 'self'; frame-src 'none'; child-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; manifest-src 'none'
```

| 指令 | 值 | 理由 |
| :--- | :--- | :--- |
| `default-src` | `'none'` | 默认拒绝一切 |
| `script-src` | `'self' 'wasm-unsafe-eval'` | 只运行包内（已签名）脚本；禁止内联脚本、`eval` / `new Function`；允许编译包内 WebAssembly |
| `style-src` | `'self' 'unsafe-inline'` | 允许包内样式与内联样式（常见 UI 框架需要）；主题变量经 CSSOM 注入，不依赖内联 `<style>` |
| `img-src` / `font-src` / `media-src` | `'self'` + `data:` / `blob:` | 包内资源与本地生成内容；**禁止**加载远程图片等资源（防追踪与数据外传） |
| `connect-src` | `'self'` | 只能 `fetch` 包内文件；**一切外部网络必须经 `net.fetch`**（受 `net.http` 权限与宿主 SSRF 防护约束） |
| `worker-src` | `'self'` | 仅包内 Worker |
| `frame-src` / `child-src` / `object-src` | `'none'` | 禁止嵌套框架与插件对象 |
| `base-uri` / `form-action` / `frame-ancestors` / `manifest-src` | `'none'` | 防 `<base>` 劫持、表单外发与被嵌入 |

### 2.5 WebView 能力封禁

宿主**必须**为插件窗口配置：

1. **导航**：只允许导航到本插件源内路径；其它一切（`http(s)://`、`file://`、其它插件源、`javascript:`、`data:` 顶层导航）拒绝。`<a target="_blank">` 与 `window.open` 新窗口请求一律拒绝（**不**自动在外部浏览器打开）。
2. **下载**：拒绝一切下载请求。
3. **权限请求**：WebView 的摄像头、麦克风、屏幕捕获、地理位置、通知、MIDI、剪贴板读取、全屏外的设备类权限请求一律自动拒绝（呼应「实时语音零 WebView 介入」红线：WebView **零**麦克风与音频设备访问权；短音频播放仅可经默认关闭的宿主原生 `voice.playClip` 注入，见 §4.3）。
4. **开发者工具**：仅在「开发者模式」开启时允许打开 DevTools。
5. **IPC 来源**：IPC handler 只接受当前 URL 属于本插件源的顶层文档消息；来源不符的消息直接丢弃、记录安全日志并销毁窗口（§7 规则 1）。

---

## 3. 消息信封

### 3.1 通用规则

- 每条消息是一个 UTF-8 JSON **文本**（对象），按 [`plugin-bridge-message.schema.json`](./schemas/plugin-bridge-message.schema.json) 校验；顶层未知字段**禁止**。
- `rhb`（RushHush Bridge 协议版本）固定 `1`；缺失或其它值的消息被宿主丢弃（不回复）。
- `type` ∈ `request` | `response` | `event`；插件只能发送 `request`，宿主只发送 `response` 与 `event`。
- 体积上限：插件 → 宿主单条 `<= 2 MiB`；宿主 → 插件单条 `<= 8 MiB`。超限请求回复 `PLUGIN_BRIDGE_PAYLOAD_TOO_LARGE`。
- 与插件包元数据不同，Bridge 消息允许浮点数（如 `storage.set` 的 `value`）；宿主解析时**必须**拒绝重复键与 `NaN` / `Infinity`。

### 3.2 请求（`request`）

```json
{ "rhb": 1, "type": "request", "id": "req-42", "method": "message.send", "params": { "content": "Now playing: track 3" }, "timeoutMs": 5000 }
```

| 字段 | 必需 | 说明 |
| :--- | :---: | :--- |
| `id` | ✅ | `^[A-Za-z0-9_-]{1,64}$`；在该窗口**未完成**请求中唯一（SDK 用自增计数生成）。与在途请求重复 → `PLUGIN_BRIDGE_BAD_MESSAGE` |
| `method` | ✅ | §4 目录中的方法名；未知 → `PLUGIN_BRIDGE_UNKNOWN_METHOD` |
| `params` | | 对象；缺省等价 `{}`。按方法 Schema 校验，失败 → `PLUGIN_BRIDGE_INVALID_PARAMS` |
| `timeoutMs` | | `100..=60000`，SDK 侧截止时间（缺省 `10000`）；宿主取 `min(timeoutMs, 方法上限)`（§3.6） |

### 3.3 响应（`response`）

```json
{ "rhb": 1, "type": "response", "id": "req-42", "ok": true, "result": { "message": { "id": "msg_01J…" } } }
{ "rhb": 1, "type": "response", "id": "req-43", "ok": false, "error": { "code": "PLUGIN_BRIDGE_PERMISSION_DENIED", "message": "permission 'message.send' was not granted", "retryable": false, "details": { "permission": "message.send" } } }
```

- 每个合法请求**恰好**收到一个响应（窗口销毁时除外）；`ok: true` ⇒ 必须有 `result`（任意 JSON，可为 `null`）且无 `error`；`ok: false` ⇒ 必须有 `error` 且无 `result`。
- 无法解析出 `id` 的畸形消息不回复，只计入宿主安全日志；可解析出 `id` 但信封非法 → `PLUGIN_BRIDGE_BAD_MESSAGE`。

### 3.4 事件（`event`）

```json
{ "rhb": 1, "type": "event", "event": "voice.speakingChanged", "seq": 17, "data": { "channelId": "ch_01J…", "speakerIds": ["u_01J…"] } }
```

- `seq` 为窗口内从 `1` 开始单调递增的整数，便于 SDK 检测丢失；`data` 按事件 Schema 校验。
- 宿主**只**推送授权集合覆盖的事件（映射见 §4.1）；握手（§3.5）完成前不推送任何事件。

### 3.5 握手与就绪

1. 页面加载后，SDK 发送 `host.getContext`；宿主返回 `HostContext`（§4.9）并将窗口标记为「就绪」。
2. 就绪前收到除 `host.getContext` 之外的请求 → `PLUGIN_BRIDGE_NOT_READY`。
3. `host.getContext` 幂等，可重复调用以获取最新上下文。
4. 宿主在 `HostContext.theme` 中回传主题，并在 SDK 注入阶段已把 §6 变量写入 `:root`，因此首帧即可正确着色。

### 3.6 超时、取消与并发

| 项 | 规则 |
| :--- | :--- |
| SDK 超时 | 请求发出后 `timeoutMs`（缺省 `10000`）内未收到响应，SDK 以 `PLUGIN_BRIDGE_TIMEOUT` 拒绝 Promise；迟到的响应被丢弃 |
| 宿主方法上限 | `net.fetch` 为 `params.timeoutMs`（缺省 `15000`，最大 `30000`）；其余方法 `10000`。超时 → `PLUGIN_BRIDGE_TIMEOUT`（`retryable: true`） |
| 取消 | SDK 的 `AbortSignal` 触发时本地以 `PLUGIN_BRIDGE_CANCELLED` 拒绝，并发送 `bridge.cancel { id }`；宿主尽力中止（如 `net.fetch`），并以 `PLUGIN_BRIDGE_CANCELLED` 回复原请求 |
| 在途并发 | 每窗口最多 `32` 个在途请求，超出 → `PLUGIN_BRIDGE_RATE_LIMITED` |
| 窗口关闭 | 推送 `bridge.closing` 后不再接受新请求；未完成请求不回复（SDK 以 `PLUGIN_BRIDGE_CANCELLED` 本地拒绝） |

### 3.7 结构化错误

`error` 对象：`{ code, message, retryable?, details? }`。`code` 为 `PLUGIN_BRIDGE_*`，或宿主代理调用服务端 REST 时原样透传的服务端错误码（如 `FORBIDDEN`、`RATE_LIMITED`、`CHANNEL_NOT_FOUND`，见 [`error-codes.md`](./error-codes.md)）；`message` 仅供调试，**不得**包含令牌、文件路径等敏感信息。

| 错误码 | `retryable` | 场景 |
| :--- | :---: | :--- |
| `PLUGIN_BRIDGE_BAD_MESSAGE` | ❌ | 信封非法、在途 `id` 重复 |
| `PLUGIN_BRIDGE_NOT_READY` | ✅ | 握手前调用 |
| `PLUGIN_BRIDGE_UNKNOWN_METHOD` | ❌ | 方法不存在（含 `ipc.*` 等 sidecar 专属能力） |
| `PLUGIN_BRIDGE_INVALID_PARAMS` | ❌ | 参数未通过 Schema 或语义校验（如槽位未在清单声明） |
| `PLUGIN_BRIDGE_PERMISSION_DENIED` | ❌ | 方法所需权限不在授权集合 |
| `PLUGIN_BRIDGE_UNAVAILABLE` | ✅ | 前置上下文缺失：无上下文频道、与服务端断开等 |
| `PLUGIN_BRIDGE_TIMEOUT` | ✅ | 超时 |
| `PLUGIN_BRIDGE_CANCELLED` | ❌ | 被取消或窗口关闭 |
| `PLUGIN_BRIDGE_RATE_LIMITED` | ✅ | 超出 §4.10 限流或在途上限 |
| `PLUGIN_BRIDGE_PAYLOAD_TOO_LARGE` | ❌ | 消息、请求体或响应体超限 |
| `PLUGIN_BRIDGE_STORAGE_QUOTA` | ❌ | `storage.kv` 超配额 |
| `PLUGIN_BRIDGE_NET_BLOCKED` | ❌ | `net.fetch` 目标被策略拒绝（非 `https`、私网/回环地址、禁用头等） |
| `PLUGIN_BRIDGE_NET_FAILED` | ✅ | `net.fetch` 网络错误（DNS、TLS、连接中断） |
| `PLUGIN_BRIDGE_HOST_ERROR` | ✅ | 宿主内部错误 |

---

## 4. 方法与事件目录（权限 1:1 映射）

### 4.1 权限映射总表

每个方法 / 事件**恰好**映射到 docs#1 权限白名单中的一个权限，或 `core`（无需权限）。机器可读映射位于 Schema 的 `x-rushhush-method-permissions` / `x-rushhush-event-permissions`。

| 权限（docs#1） | 方法 | 事件 |
| :--- | :--- | :--- |
| `core`（无需权限） | `host.getContext` `bridge.cancel` `window.setTitle` `window.close` | `theme.changed` `window.visibilityChanged` `bridge.closing` |
| `voice.state` | `voice.getState` `voice.playClip` | `voice.stateChanged` `voice.speakingChanged` |
| `channel.read` | `channel.getCurrent` `channel.list` | `channel.currentChanged` |
| `message.read` | `message.list` | `message.created` `message.updated` |
| `message.send` | `message.send` | — |
| `storage.kv` | `storage.get` `storage.set` `storage.delete` `storage.keys` | — |
| `ui.slots` | `ui.updateSlot` `ui.toast` | `ui.slotActivated` |
| `net.http` | `net.fetch` | — |
| `ipc.control` | — **不向 `web-extension` 暴露**（`sidecar` 专属） | — |
| `net.local_loopback` | — **不向 `web-extension` 暴露**（`sidecar` 专属） | — |

> **`web-extension` 权限语义规则**：清单 `kind: web-extension` 且 `permissions` 含 `ipc.control` 或 `net.local_loopback` 时，宿主在 docs#1 §4.5 第 13 步（语义检查）以 `PLUGIN_MANIFEST_INVALID` 拒绝安装 / 打开；`roomPlugins` Schema 也不允许声明这两项。该规则不改动 docs#1 冻结的清单 Schema。

### 4.2 核心（`core`）

| 方法 | `params` | `result` | 说明 |
| :--- | :--- | :--- | :--- |
| `host.getContext` | `{}` | `HostContext` | 握手 / 获取上下文（§3.5） |
| `bridge.cancel` | `{ id }` | `{}` | 取消在途请求（§3.6）；`id` 不存在时也返回成功 |
| `window.setTitle` | `{ title: 1..80 }` | `{}` | 设置窗口标题；宿主**必须**在标题前保留插件名前缀（如 `Soundboard — <title>`），防止伪装宿主窗口 |
| `window.close` | `{}` | `{}` | 请求关闭自身窗口（随后推送 `bridge.closing { reason: "plugin_requested" }`） |

| 事件 | `data` | 说明 |
| :--- | :--- | :--- |
| `theme.changed` | `{ name, variables }` | 主题变化（Phase 2B 仅 `graphite-dark`，为前向兼容保留）；宿主同时更新 `:root` 变量 |
| `window.visibilityChanged` | `{ visible, focused }` | 窗口可见性 / 焦点变化（插件**应当**在不可见时暂停动画） |
| `bridge.closing` | `{ reason }` | 即将销毁窗口（§2.1）。`reason` ∈ `user_closed` `plugin_requested` `plugin_disabled` `plugin_updated` `permission_revoked` `room_plugin_removed` `server_disconnected` `host_shutdown` |

### 4.3 `voice.state`（只读语音状态与可选短音频注入）

| 方法 / 事件 | `params` / `data` | `result` | 说明 |
| :--- | :--- | :--- | :--- |
| `voice.getState` | `{}` | `VoiceState` | 当前用户所在语音频道的状态；未在语音中时 `inVoice: false`、其余为 `null` / `[]`（不报错） |
| `voice.playClip` | `{ pcm16Base64, sampleRate, channels, gain?, clipId? }` | `VoicePlayClipResult` | **可选**桌面原生短音频 PCM16LE 注入（向后兼容增量，复用 `voice.state` 权限，不新增/修改冻结的 `apiVersion: 2` 权限白名单）；受下文硬性宿主不变量约束 |
| `voice.stateChanged` | `VoiceState` | — | 任一字段变化时推送完整快照（节流 `>= 250ms`） |
| `voice.speakingChanged` | `{ channelId, speakerIds }` | — | 活跃说话人变化（节流 `250ms`，与 `sfu.speakers` 一致） |

**只读边界**：`voice.getState` 及事件严格只读；Bridge 不提供静音、闭麦、切换传输、麦克风采集、任意实时音频流或 Game LAN 控制等接口。

**`voice.playClip` 参数与结果**（Schema：`$defs["params.voice.playClip"]` / `$defs.voicePlayClipResult`；`additionalProperties: false`）：

- 请求 `params`：
  - `pcm16Base64`（必需，`string`）：标准带填充 RFC 4648 Base64（`minLength: 4`，`maxLength: 700000`），编码小端序有符号 16 位 PCM（`PCM16LE`）；须帧对齐（解码字节数 `% (channels * 2) === 0`）。
  - `sampleRate`（必需，常量 `48000`）：采样率（Hz）。
  - `channels`（必需，`1 | 2`）：单声道或交错双声道。
  - `gain`（可选，`number`，`0..1`）：单次片段增益系数（缺省 `1.0`），宿主侧与用户独立的「插件音频增益」滑块相乘。
  - `clipId`（可选，`string`，`^[A-Za-z0-9._-]{1,64}$`）：调用方自定义标识，供宿主审计与冷却诊断使用。
- 响应 `result`：`{ accepted: boolean, durationMs: integer, cooldownMs?: integer }`。当用户未启用插件音频注入、当前未在语音频道中或仍处于冷却期时，宿主**可以**以 `ok: true` 返回 `accepted: false`（冷却期附带剩余 `cooldownMs`）。参数格式非法、Base64 无法解码、解码体积超限、时长超限或未帧对齐 → `PLUGIN_BRIDGE_INVALID_PARAMS`；极端高频洪泛 → `PLUGIN_BRIDGE_RATE_LIMITED`。

**`voice.playClip` 硬性宿主不变量**（宿主**必须**强制执行，插件无法绕过）：

1. **体积、时长与冷却上限**：最大片段时长 **`<= 5000ms`**；最大解码后 PCM **`<= 512 KiB`（`524288` 字节）**（48 kHz 单声道 5000 ms 为 480,000 字节；48 kHz 双声道受 512 KiB 上限约束约 2730 ms）；单插件冷却时间 **`>= 1500ms`**。`700000` 字符的 Base64 字符串位于 §3.1 单条请求 `<= 2 MiB` 上限之内。
2. **混音位置（DSP / VAD 之后）**：片段**必须**在麦克风 DSP / DeepFilterNet3 / RNNoise / VAD **之后**混入上行 Opus 编码流，确保注入音频不会被降噪/门限误裁剪，也**不会**误触发麦克风说话状态指示器（含 `voice.speakingChanged`）。
3. **默认关闭与独立增益**：该能力**默认关闭**，直到用户在 Desktop 设置中显式开启「插件音频注入」；同时提供独立的**插件音频增益滑块**控制最终混音音量。
4. **零 WebView 音频设备权限**：严格保持 WebView 对麦克风及任何音频设备的零访问权限（§2.5）；插件页面不得获取原始音频流或录音权限。
5. **向后兼容**：旧版宿主返回 `PLUGIN_BRIDGE_UNKNOWN_METHOD`，插件**应当**据此优雅降级。

**Game LAN 可选只读字段**（向后兼容增量，复用 `voice.state` 权限，不新增权限）：`VoiceMember` 可选携带 `gameLanActive`（`boolean`）、`virtualIpv4`（不含 CIDR 后缀的 IPv4 点分十进制字符串或 `null`）、`gameLanChannelId`（频道 ID 字符串或 `null`）。

- 三个字段均为**可选**：缺省/省略（如旧版宿主）语义为「未知或未激活」，插件不得假定其存在。
- **严格只读**：宿主**禁止**透出 `networkSecret`、`bootstrapPeers`、`MeshTicket` 等凭据；若内部 `virtualIpv4` 含 `/prefix`（如 `MeshTicket` 中的 `"10.144.12.5/24"`），**必须**剥离后缀后再以 `"10.144.12.5"` 形式提供。
- **`VoiceState` 不重复定义顶层 Game LAN 摘要字段**：当前用户的状态由 `VoiceState.self` 承载，队友状态由 `VoiceState.members[]` 承载；`inVoice: false` 时 `self` 为 `null`、`members` 为 `[]`（`voice.state` 不建模未加入语音时的独立 Game LAN 状态）。

### 4.4 `channel.read`

| 方法 / 事件 | `params` / `data` | `result` | 说明 |
| :--- | :--- | :--- | :--- |
| `channel.getCurrent` | `{}` | `{ channel: ChannelSummary \| null }` | 上下文频道 |
| `channel.list` | `{}` | `{ channels: ChannelSummary[] }` | 当前用户可见的频道列表 |
| `channel.currentChanged` | `{ channel: ChannelSummary \| null }` | — | 上下文频道切换，或其属性被 `channel.updated` 修改 |

### 4.5 `message.read` / `message.send`

| 方法 / 事件 | 权限 | `params` / `data` | `result` | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `message.list` | `message.read` | `{ before?, limit?: 1..50 }` | `{ messages: MessageSummary[] }` | **仅上下文频道**，按时间倒序分页 |
| `message.created` | `message.read` | `{ message }` | — | 上下文频道新消息 |
| `message.updated` | `message.read` | `{ message }` | — | 上下文频道消息更新（如置顶） |
| `message.send` | `message.send` | `{ content: 1..2000 }` | `{ message }` | 以当前用户身份向**上下文频道**发送纯文本（宿主代理 `POST /channels/{channelId}/messages`，服务端错误码原样透传）；不支持附件；无上下文频道 → `PLUGIN_BRIDGE_UNAVAILABLE` |

`MessageSummary.attachments` 只含元数据（`id` `filename` `contentType` `size` `isImage`），**禁止**暴露附件下载 URL（可能携带签名令牌）。

### 4.6 `storage.kv`

| 方法 | `params` | `result` | 说明 |
| :--- | :--- | :--- | :--- |
| `storage.get` | `{ key }` | `{ value }` | 不存在时 `value: null` |
| `storage.set` | `{ key, value }` | `{}` | `value` 为任意 JSON |
| `storage.delete` | `{ key }` | `{}` | 不存在时也成功 |
| `storage.keys` | `{ prefix? }` | `{ keys: string[] }` | 字典序 |

- `key`：`^[A-Za-z0-9._:-]{1,128}$`；单个 `value` 序列化后 `<= 64 KiB`；每个命名空间总量 `<= 1 MiB`、`<= 1024` 个键，超限 → `PLUGIN_BRIDGE_STORAGE_QUOTA`。
- 命名空间 = `(服务端源, plugin id)`：同一插件在不同服务器上的数据相互隔离，防止跨服务器关联追踪；卸载插件时删除其全部命名空间。

### 4.7 `ui.slots`

| 方法 / 事件 | `params` / `data` | `result` | 说明 |
| :--- | :--- | :--- | :--- |
| `ui.updateSlot` | `{ slot, label?, tooltip?, badge? }` | `{}` | 更新插件在宿主原生槽位入口（如 `VoiceDockAction`）上的文案 / 角标；`slot` 必须出现在清单 `ui.slots` 中，否则 `PLUGIN_BRIDGE_INVALID_PARAMS`；`badge: null` 清除角标 |
| `ui.toast` | `{ message: 1..200, level? }` | `{}` | 宿主原生提示条，`level` ∈ `info` `success` `warning` `error`；宿主**必须**标注插件名，不得渲染为宿主系统通知 |
| `ui.slotActivated` | `{ slot, context? }` | — | 用户点击插件槽位入口；`context` 可含 `channelId` / `userId`（来自频道 / 成员右键菜单） |

宿主原生渲染全部文案（纯文本，不解析 HTML / Markdown）。

### 4.8 `net.http`

| 方法 | `params` | `result` |
| :--- | :--- | :--- |
| `net.fetch` | `{ url, method?, headers?, body?, bodyEncoding?, timeoutMs? }` | `{ url, status, headers, body, bodyEncoding }` |

宿主代发 HTTP 请求，规则如下（违反 → `PLUGIN_BRIDGE_NET_BLOCKED`，除非另注）：

1. 仅 `https://`；`url` **禁止**包含用户信息（`user:pass@`）、`#` 片段、反斜杠、空白或控制字符；`method` ∈ `GET` `HEAD` `POST` `PUT` `PATCH` `DELETE`。
2. DNS 解析后**每次连接**都检查目标 IP：拒绝回环、私有（RFC 1918 / ULA）、链路本地、CGNAT、组播、未指定地址（防 SSRF 与 DNS 重绑定）；本地网络访问属于 `sidecar` 专属的 `net.local_loopback`。
3. 重定向最多 `3` 次，每跳重新执行规则 1–2，且禁止 `https → http` 降级。
4. 禁止设置的请求头：`Host` `Cookie` `Cookie2` `Origin` `Referer` `Connection` `Content-Length` `Transfer-Encoding` `TE` `Upgrade` `Expect` `Keep-Alive` `Proxy-*` `Sec-*`；宿主固定 `User-Agent: RushHushPlugin/<id>@<version>`；**绝不**附带 RushHush 访问令牌、Cookie 或客户端证书。
5. 请求体解码后 `<= 1 MiB`；响应体 `<= 4 MiB`，超限 → `PLUGIN_BRIDGE_PAYLOAD_TOO_LARGE`；响应头去除 `Set-Cookie`。
6. 响应 `body`：`Content-Type` 为文本类（`text/*`、`application/json`、`application/xml`、`+json`、`+xml`）且为合法 UTF-8 时 `bodyEncoding: "utf8"`，否则 `"base64"`。
7. 网络层失败（DNS / TLS / 连接中断）→ `PLUGIN_BRIDGE_NET_FAILED`；HTTP 4xx / 5xx **不是**错误，按 `ok: true` 返回 `status`。

### 4.9 数据类型

完整定义见 Schema `$defs`（`hostContextResult`、`voiceState`、`channelSummary`、`messageSummary`、`fetchResult` 等）。

```ts
interface HostContext {
  bridgeVersion: 1;
  plugin: { id: string; version: string; name: string };           // 来自已签名清单
  grantedPermissions: Permission[];                                  // 授权集合
  launch: { source: "user" | "roomPlugin"; slot?: Slot };
  host: { app: "rushhush-desktop"; version: string; os: "windows" | "macos" | "linux" };
  locale: string;                                                    // BCP 47，如 "zh-CN"
  theme: { name: "graphite-dark"; variables: Record<string, string> };
}
interface VoiceMember {
  userId: string; displayName: string; muted: boolean; deafened: boolean; serverMuted: boolean; speaking: boolean;
  gameLanActive?: boolean;           // 可选只读；缺省视为未知/未激活
  virtualIpv4?: string | null;       // 可选只读；不含 CIDR 后缀的 IPv4（如 "10.144.12.5"）或 null
  gameLanChannelId?: string | null;  // 可选只读；Game LAN 所属频道 ID 或 null
}
interface VoiceState {
  inVoice: boolean; channelId: string | null;
  activeTransport: "sfu" | "p2p_direct" | "p2p_relayed" | null;
  self: VoiceMember | null; members: VoiceMember[];
}
interface VoicePlayClipResult {
  accepted: boolean;
  durationMs: number;
  cooldownMs?: number;
}
interface ChannelSummary { id: string; name: string; kind: "category" | "voice" | "text"; parentId: string | null; userLimit?: number; hasPassword: boolean }
interface MessageSummary {
  id: string; channelId: string; authorId: string; authorDisplayName: string; content: string; pinned: boolean;
  attachments: { id: string; filename: string; contentType: string; size: number; isImage: boolean }[];
  createdAt: string; editedAt?: string | null;
}
interface FetchResult { url: string; status: number; headers: Record<string, string>; body: string; bodyEncoding: "utf8" | "base64" }
```

`ChannelSummary` **不**包含密码、`roomPlugins` 或任何管理字段；`HostContext` **不**包含服务端地址、用户令牌或设备信息。

### 4.10 限流（每插件窗口）

| 范围 | 上限 |
| :--- | :--- |
| 在途请求 | `32` |
| `voice.playClip` | 每插件冷却 `>= 1500ms`（冷却期内返回 `accepted: false` 与 `cooldownMs`；超额洪泛返回 `PLUGIN_BRIDGE_RATE_LIMITED`） |
| `message.send` | `5` 次 / `10s`（另受服务端 `RATE_LIMITED` 约束） |
| `ui.toast` | `3` 次 / `10s` |
| `ui.updateSlot` | `10` 次 / `s` |
| `net.fetch` | `4` 并发、`60` 次 / `min` |
| `storage.set` / `storage.delete` | `60` 次 / `min` |

超限 → `PLUGIN_BRIDGE_RATE_LIMITED`（`details.retryAfterMs` 给出建议等待时间）。

---

## 5. JS SDK 接口

宿主注入的全局对象（规范性接口；`call()` 是唯一传输入口，命名空间辅助函数为其语法糖）：

```ts
type Permission = "voice.state" | "channel.read" | "message.read" | "message.send" | "storage.kv" | "ui.slots" | "net.http";

interface RushHushPluginBridge {
  readonly protocolVersion: 1;
  /** 执行握手（host.getContext），幂等；就绪前其它调用会被宿主拒绝。 */
  ready(): Promise<HostContext>;
  /** 发送请求；失败时以 RushHushBridgeError 拒绝。 */
  call<T = unknown>(method: string, params?: object, options?: { timeoutMs?: number; signal?: AbortSignal }): Promise<T>;
  /** 订阅事件，返回取消订阅函数。 */
  on(event: string, handler: (data: any) => void): () => void;
  off(event: string, handler: (data: any) => void): void;
  /** 语法糖：与 §4 方法一一对应，例如 */
  voice: {
    getState(): Promise<VoiceState>;
    playClip(p: { pcm16Base64: string; sampleRate: 48000; channels: 1 | 2; gain?: number; clipId?: string }): Promise<VoicePlayClipResult>;
  };
  channel: { getCurrent(): Promise<{ channel: ChannelSummary | null }>; list(): Promise<{ channels: ChannelSummary[] }> };
  message: { list(p?: { before?: string; limit?: number }): Promise<{ messages: MessageSummary[] }>; send(p: { content: string }): Promise<{ message: MessageSummary }> };
  storage: { get(key: string): Promise<unknown>; set(key: string, value: unknown): Promise<void>; delete(key: string): Promise<void>; keys(prefix?: string): Promise<string[]> };
  ui: { updateSlot(p: { slot: string; label?: string; tooltip?: string; badge?: string | null }): Promise<void>; toast(message: string, level?: "info" | "success" | "warning" | "error"): Promise<void> };
  net: { fetch(p: { url: string; method?: string; headers?: Record<string, string>; body?: string; bodyEncoding?: "utf8" | "base64"; timeoutMs?: number }): Promise<FetchResult> };
  window: { setTitle(title: string): Promise<void>; close(): Promise<void> };
}

declare class RushHushBridgeError extends Error {
  readonly code: string;            // PLUGIN_BRIDGE_* 或透传的服务端错误码
  readonly retryable: boolean;
  readonly details?: Record<string, unknown>;
}

declare const RushHushPluginBridge: RushHushPluginBridge;
```

辅助函数与 `call()` 的精确映射：`storage.get(key)` 调用 `call("storage.get", { key })` 并解包 `.value`；`storage.keys(prefix)` 调用 `call("storage.keys", prefix === undefined ? {} : { prefix })` 并解包 `.keys`；`storage.set(key, value)`、`storage.delete(key)`、`ui.toast(message, level)`、`window.setTitle(title)`、`window.close()`、`ui.updateSlot(p)` 将参数封装为 §4 对象调用并在收到 `{}` 后返回 `void`；其余辅助函数直接透传 `call()` 的对象参数与结果。

示例：

```js
const ctx = await RushHushPluginBridge.ready();
if (ctx.grantedPermissions.includes("voice.state")) {
  RushHushPluginBridge.on("voice.speakingChanged", ({ speakerIds }) => render(speakerIds));
}
try {
  await RushHushPluginBridge.message.send({ content: "🎵 Now playing" });
} catch (e) {
  if (e.code === "PLUGIN_BRIDGE_PERMISSION_DENIED") hideSendButton();
}
```

---

## 6. 主题 CSS Variables（石墨灰暗黑 `graphite-dark`）

宿主在 SDK 注入阶段经 CSSOM（`document.documentElement.style.setProperty`）写入以下变量，并设置 `<html data-rh-theme="graphite-dark">` 与 `color-scheme: dark`；同一组键值经 `HostContext.theme.variables` / `theme.changed` 提供给 Canvas 等非 CSS 场景。色值与 [`design/ui-spec.md`](../design/ui-spec.md) §1 视觉 Token 一一对应（变量名 = `--rh-` + Token 名）。宿主**可以**新增变量（不提升 `bridgeVersion`），但**不得**删除或改名下表变量。

| 变量 | 值 | 对应 Token / 用途 |
| :--- | :--- | :--- |
| `--rh-bg-rail` | `#1A1C1F` | `bg-rail` 窗口外框 |
| `--rh-bg-input` | `#1F2225` | `bg-input` 输入框、下凹控件 |
| `--rh-bg-recessed` | `#292B2F` | `bg-recessed` 次级下凹容器 |
| `--rh-bg-panel` | `#2E3137` | `bg-panel` 面板、卡片 |
| `--rh-bg-canvas` | `#36393E` | `bg-canvas` 主画布（插件页面推荐 `body` 背景） |
| `--rh-bg-surface` | `#3B3F47` | `bg-surface` 激活控件、卡片内层 |
| `--rh-bg-hover` | `#464B55` | `bg-hover` 按钮悬停 |
| `--rh-bg-button` | `#4F545C` | `bg-button` 中性按钮、滑块底轨 |
| `--rh-bg-popover` | `#0F1214F5` | `bg-popover` 浮层、Tooltip |
| `--rh-opacity-hover` | `#FFFFFF0A` | `opacity-hover` 行悬停柔底 |
| `--rh-opacity-active` | `#FFFFFF14` | `opacity-active` 选中柔底 |
| `--rh-line-divider` | `#303237` | `line-divider` 分割线 |
| `--rh-border-subtle` | `#3E414B` | `border-subtle` 默认描边 |
| `--rh-border-strong` | `#4F545C` | `border-strong` 强调描边 |
| `--rh-text-primary` | `#FFFFFF` | `text-primary` 主标题 |
| `--rh-text-secondary` | `#D2D3D7` | `text-secondary` 正文 |
| `--rh-text-muted` | `#8B8D94` | `text-muted` 说明文案 |
| `--rh-text-disabled` | `#55565A` | `text-disabled` 禁用文案 |
| `--rh-brand-fill` | `#2D7D46` | `brand-fill` 品牌主绿填充 |
| `--rh-brand-text` | `#7DD95E` | `brand-text` 品牌绿文字 / 说话光环 |
| `--rh-brand-h` | `linear-gradient(270deg, #87A96D, #409B72 57.72%, #286E81)` | `brand-h` 主操作按钮渐变（用于 `background`） |
| `--rh-status-p2p` | `#7DD95E` | `status-p2p` P2P 直连 |
| `--rh-status-p2p-soft` | `#253A2B` | `status-p2p-soft` |
| `--rh-accent-sfu` | `#4AA3E8` | `accent-sfu` SFU / 信息强调 |
| `--rh-accent-sfu-soft` | `#233747` | `accent-sfu-soft` |
| `--rh-status-relay` | `#FFB40A` | `status-relay` 警告 |
| `--rh-status-relay-soft` | `#3F351E` | `status-relay-soft` |
| `--rh-status-danger` | `#F64E54` | `status-danger` 错误 / 危险 |
| `--rh-status-danger-soft` | `#42282B` | `status-danger-soft` |
| `--rh-status-danger-fill` | `#D83C3F` | `status-danger-fill` 危险按钮实底 |
| `--rh-font-family` | `system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif` | 正文字体栈 |
| `--rh-font-family-mono` | `ui-monospace, "Cascadia Mono", "SF Mono", Menlo, Consolas, monospace` | 等宽字体栈 |
| `--rh-font-size` | `14px` | 基准字号 |
| `--rh-radius-sm` | `4px` | 小圆角（标签、角标） |
| `--rh-radius-md` | `8px` | 中圆角（按钮、浮层） |
| `--rh-radius-lg` | `12px` | 大圆角（卡片、对话框） |
| `--rh-shadow-popover` | `0 6px 20px rgba(0, 0, 0, 0.5)` | 浮层阴影 |

```css
body { margin: 0; background: var(--rh-bg-canvas); color: var(--rh-text-secondary); font: var(--rh-font-size)/1.5 var(--rh-font-family); }
button.primary { background: var(--rh-brand-h); color: var(--rh-text-primary); border: 0; border-radius: var(--rh-radius-md); }
```

---

## 7. 宿主侧强制规则（来源与权限）

宿主对每条来自插件窗口的消息按以下顺序处理，任一步失败即停止（不执行任何副作用）：

1. **来源校验**：消息必须来自该窗口顶层文档，且其当前 URL 的源等于 §2.2 推导出的本插件源；否则丢弃、记录安全日志并以 `bridge.closing`（`plugin_disabled`）销毁窗口。宿主**禁止**依据消息内容中的任何字段判断来源。
2. **体积与解析**：超过 §3.1 上限 → `PLUGIN_BRIDGE_PAYLOAD_TOO_LARGE`；非 JSON / 重复键 / 无法识别 → 丢弃或 `PLUGIN_BRIDGE_BAD_MESSAGE`。
3. **信封校验**：按 Schema 校验 `rhb` / `type` / `id` / `timeoutMs`；插件发送 `response` / `event` → `PLUGIN_BRIDGE_BAD_MESSAGE`。
4. **就绪检查**：§3.5。
5. **方法查找**：不在 §4 目录 → `PLUGIN_BRIDGE_UNKNOWN_METHOD`。
6. **权限裁决**：方法映射的权限（`core` 除外）必须 ∈ 授权集合；授权集合 = 用户在 §9 中批准的已签名清单权限（不信任页面、`roomPlugins` 声明或 `index.json` 中的权限副本）→ 否则 `PLUGIN_BRIDGE_PERMISSION_DENIED`。
7. **参数校验**：方法 Schema + 语义规则（槽位已声明、上下文频道存在等）→ `PLUGIN_BRIDGE_INVALID_PARAMS` / `PLUGIN_BRIDGE_UNAVAILABLE`。
8. **限流**：§4.10。
9. **执行**：宿主以当前用户身份代理调用，**永不**向页面暴露访问令牌、刷新令牌、服务端 URL 凭证、MeshTicket 或文件系统路径；服务端错误码原样透传。
10. **事件过滤**：推送事件前再次检查映射权限 ∈ 授权集合，并只推送上下文频道相关的消息 / 频道事件。

附加规则：

- 授权在运行期被撤销（「设置 → 插件管理」）、插件被停用或升级时，宿主以对应 `reason` 关闭窗口；下次打开按 §9.4 重新评估。
- 宿主**必须**为 Bridge 记录每窗口的调用审计（方法、结果码、耗时；不记录参数内容），保留在本地日志环形缓冲中供「插件管理 → 日志」查看。

---

## 8. 频道级 `roomPlugins` 协议

### 8.1 数据模型

`Channel.roomPlugins` 是 `RoomPlugin` 数组（`<= 8` 项），机器可读定义为 [`plugin-room-plugins.schema.json`](./schemas/plugin-room-plugins.schema.json)，REST 定义为 [`openapi.yaml`](./openapi.yaml) `components.schemas.RoomPlugin`（二者由 CI 校验逐字段一致）。

```json
[
  { "id": "community.soundboard", "kind": "web-extension", "version": "0.1.0",
    "permissions": ["voice.state", "channel.read", "storage.kv", "ui.slots"],
    "keyId": "sha256:b8fb78af3ff9f41a5e9cf6c4ade3f2ea4bb5ec7e1d8df3cd59571c6781a13227",
    "note": "Channel soundboard (approved by admins)" },
  { "id": "community.whiteboard", "kind": "web-extension", "version": "1.2.0-beta.1",
    "downloadUrl": "/plugins/community.whiteboard-1.2.0-beta.1.rhplugin",
    "sha256": "<64-hex>", "size": 123456 }
]
```

| 字段 | 必需 | 说明 |
| :--- | :---: | :--- |
| `id` | ✅ | 与 docs#1 V2 清单 `id` 规则相同（小写） |
| `kind` | ✅ | **固定 `web-extension`**。`wasm` / `sidecar` / `audio-dsp` 或任何可执行内容一律禁止 |
| `version` | ✅ | **精确** SemVer（不接受范围）；客户端不自动升级 / 降级房间插件 |
| `permissions` | | 已签名清单 `permissions` 的预览副本，枚举仅限 Bridge 可暴露的 7 项（无 `ipc.control` / `net.local_loopback`）；与已签名清单集合不一致 → `PLUGIN_ROOM_DECLARATION_MISMATCH` |
| `keyId` | | 签名公钥固定（pin）：包签名 `keyId` 必须等于该值，否则 `PLUGIN_ROOM_DECLARATION_MISMATCH` |
| `downloadUrl` | | 服务端托管的 `.rhplugin`：绝对 `http(s)` URL 或以 `/` 开头、相对**服务端源**解析的路径（均**禁止**用户信息 `user:pass@`、`#` 片段、反斜杠、空白与控制字符）；`http://` 仅在 docs#1 §6.3 插件库 URL 例外条件下允许。省略时客户端在**生效插件库**（`ServerInfo.pluginRegistryUrl`，为空则官方插件库）中按 `(id, version)` 查找条目 |
| `sha256` / `size` | `downloadUrl` 时必需 | 整个 `.rhplugin` 文件的小写十六进制 SHA-256 与字节数（先于解析比对，失败 → `PLUGIN_HASH_MISMATCH`） |
| `note` | | 管理员备注（`<= 200`），**不可信**：只按纯文本显示并标注「来自服务器管理员」 |

### 8.2 服务端校验规则（`rushhush-server`）

`POST /channels` 与 `PATCH /channels/{channelId}` 接受可选 `roomPlugins`；`PATCH` 中 `roomPlugins` 为**整体替换**（省略 = 不变，`[]` = 清空）。仅 `owner` / `admin` 可写（否则 `403 FORBIDDEN`）。服务端**必须**在持久化前完成：

| # | 规则 | 失败响应 |
| :-: | :--- | :--- |
| 1 | 任一条目 `kind` 缺失或不是 `web-extension`（如 `sidecar` / `wasm` / `audio-dsp`），或带有 `entrypoint` / `entrypoints` 等可执行声明字段（优先于规则 2 判定） | `400 PLUGIN_ROOM_KIND_FORBIDDEN`（`details: { index, kind?, field? }`） |
| 2 | 条目未通过 Schema（字段类型、`id` / `version` 格式、未知字段、`downloadUrl` 缺 `sha256` / `size`、非法权限等） | `400 PLUGIN_ROOM_PLUGINS_INVALID`（`details: { index, field }`） |
| 3 | 同一频道内 `id` 重复，或条目数 `> 8` | `400 PLUGIN_ROOM_PLUGINS_INVALID` |
| 4 | 频道 `kind` 为 `category` 且 `roomPlugins` 非空 | `400 PLUGIN_ROOM_PLUGINS_INVALID` |
| 5 | 未给出 `downloadUrl` 且服务端持有**有效的**插件库缓存时：`(id, version)` 不存在或已 `yanked` | `400 PLUGIN_ROOM_PLUGINS_INVALID` |
| 6 | 同上条件下，索引条目 `kind` ≠ `web-extension`，或 `platforms` ≠ `["desktop"]` | `400 PLUGIN_ROOM_KIND_FORBIDDEN` |
| 7 | 同上条件下，声明了 `permissions` / `keyId` 且与索引条目不一致 | `400 PLUGIN_ROOM_PLUGINS_INVALID` |

- 插件库不可达时服务端**可以**跳过 5–7（客户端仍会完整验证）。服务端**不得**为 `roomPlugins` 下载、解包或执行插件。
- 成功写入后记录审计日志 `channel.updated`（`details.roomPlugins` 记录变更前后的 `id@version` 列表），并按 §8.3 广播。
- 服务端返回的 `Channel.roomPlugins` 按存储顺序原样回显（顺序即客户端展示顺序）；未实现 Phase 2B 的旧服务端省略该字段，客户端视为 `[]`。

### 8.3 下发

| 通道 | 载体 |
| :--- | :--- |
| REST | `GET /channels`、`POST /channels`、`PATCH /channels/{channelId}` 返回的 `Channel.roomPlugins` |
| WS | `session.snapshot.channels[].roomPlugins`、`channel.created.channel.roomPlugins`、`channel.updated.channel.roomPlugins`（见 [`ws-events.md`](./ws-events.md)） |

客户端收到 `channel.updated` 时：

- 条目被移除 → 关闭以该频道 `roomPlugin` 身份打开的窗口（`bridge.closing { reason: "room_plugin_removed" }`）；
- `version` / `keyId` / `downloadUrl` / `sha256` 变化 → 当前窗口保持运行，频道插件条目显示「有新版本」；用户下次打开时按 §8.4 重新解析，并按 §9.4 判断是否需要重新确认；
- 新增条目 → 只在频道 UI 中展示入口，**不**下载、**不**打开。

### 8.4 客户端解析与打开流程（`rushhush-desktop`）

```mermaid
sequenceDiagram
    participant U as 用户
    participant D as Desktop 宿主
    participant R as 插件库 / 服务端托管
    participant W as wry 插件窗口
    U->>D: 点击频道插件条目
    D->>D: 丢弃 kind ≠ web-extension 的条目（防御服务端违规）
    D->>R: 解析来源：downloadUrl 或 生效插件库 index.json (id, version)
    R-->>D: .rhplugin
    D->>D: docs#1 §4.5 完整验证（整包 SHA-256 → ZIP → Schema → 吊销 → 受信公钥 → 验签 → 逐文件摘要 → 语义 → 索引一致性）
    D->>D: §8.4 声明一致性校验
    alt 无匹配信任记录或命中 §9.4 触发条件
        D->>U: 信任与权限确认对话框（§9）
        U-->>D: 允许 / 拒绝
    end
    D->>W: 允许：创建窗口（§2），注入 SDK 与主题
    Note over D,W: 拒绝：PLUGIN_TRUST_DENIED，插件绝不执行
```

1. **不预取**：客户端**禁止**在用户点击之前下载房间插件（避免服务端借 `downloadUrl` 追踪在线用户或推送大文件）；入口仅显示 `id`、`version` 与（若有）`note` / `permissions` 预览。
2. **客户端防御**：即使服务端违规下发，客户端也**必须**忽略 `kind` ≠ `web-extension` 或未通过 Schema 的条目（仅记录日志），绝不尝试下载。
3. **验证**：下载内容走 docs#1 §4.5 全流程，`dev`、`signatureStatus`、吊销与受信公钥规则完全不变；签名公钥来自服务端 `pluginTrustedKeys` 且尚未确认时，先弹出 docs#1 §4.2 的**公钥信任确认**，用户拒绝 → `PLUGIN_TRUST_DENIED`。
4. **声明一致性**：已验签清单必须满足：`id`、`version` 与声明相同；`kind == "web-extension"`；`platforms == ["desktop"]`；声明了 `permissions` 时集合相等；声明了 `keyId` 时签名 `keyId` 相同；清单权限不含 `ipc.control` / `net.local_loopback`（否则 `PLUGIN_MANIFEST_INVALID`，§4.1）。其余不一致 → `PLUGIN_ROOM_DECLARATION_MISMATCH`。
5. **缓存**：已验证的房间插件包按 `(插件库或下载源, id, version, sha256)` 缓存在本地插件目录，与用户自行安装的插件共享 docs#1 §4.5 #15 的原子解包；缓存命中仍执行加载期复验。
6. **启动**：以 `launch.source = "roomPlugin"` 打开窗口，上下文频道固定为声明频道；授权集合 = 信任记录中批准的权限。

---

## 9. 首次打开信任确认对话框

适用于两类场景：**首次打开 `roomPlugins` 插件**（必需），以及**首次打开用户自行安装的 `web-extension`**（同一对话框，来源字段不同）。对话框由宿主以 `iced` 原生模态窗口渲染，**不得**使用 WebView。

### 9.1 展示字段

| 区块 | 字段 | 数据来源 | 说明 |
| :--- | :--- | :--- | :--- |
| 来源 | **来源服务器** | 当前连接的 `ServerInfo.name` + 服务端源主机名（如 `voice.example.com`） | `roomPlugin` 时必需；主机名以等宽字体完整显示，**不得**仅显示服务器自称名称 |
| 来源 | 声明频道 | `Channel.name` | `roomPlugin` 时显示 |
| 来源 | **包来源** | `官方插件库` / `服务器自定义插件库 (<host>)` / `服务器托管 (<downloadUrl host>)` / `本地文件` | 与「插件管理」来源徽标一致（`plugin-v2-server-desktop.md` §5.1） |
| 插件 | **名称、`id`、版本** | 已签名 `manifest.json` 的 `name` / `id` / `version` | 名称来自已签名清单，而非 `roomPlugins` 或索引 |
| 插件 | 作者、主页、描述 | 已签名清单 `author` / `homepage` / `description` | 可选字段，纯文本 |
| 插件 | 类型 | 固定显示「自定义界面插件（沙箱 WebView）」 | 即 `kind: web-extension` |
| 签名 | **签名状态** | docs#1 `signatureStatus`：`verified` / `untrusted` / `unsigned` | `verified` 显示绿色「已验证签名」；`untrusted` / `unsigned`（仅开发者模式可达）显示红色风险徽标与「未验证 / 未签名，可能被篡改」警示 |
| 签名 | 签名者 | `keyId` 前 16 位十六进制 + 公钥标签（`官方` / `服务器提供的自定义公钥（已确认）`） | `unsigned` 时显示「无」 |
| 权限 | **请求的权限列表** | 已签名清单 `permissions`（逐项） | 每项显示本地化说明与风险级别（见下表）；无权限时显示「不请求任何权限」 |
| 备注 | 管理员备注 | `RoomPlugin.note` | 标注「来自服务器管理员，未经验证」 |
| 变更 | 与上次批准的差异 | 信任记录 | 重新确认（§9.4）时高亮新增权限、签名者变化或来源变化 |

| 权限 | 说明文案（参考） | 风险 |
| :--- | :--- | :---: |
| `net.http` | 代表你访问互联网上的 HTTPS 服务 | 高 |
| `message.send` | 以你的身份在本频道发送消息 | 高 |
| `message.read` | 读取本频道的聊天消息 | 中 |
| `voice.state` | 查看语音频道成员、静音状态与谁在说话 | 中 |
| `channel.read` | 查看频道列表与当前频道信息 | 低 |
| `storage.kv` | 在本机保存少量插件数据 | 低 |
| `ui.slots` | 在语音底座 / 菜单中显示入口与提示 | 低 |

### 9.2 交互约束

1. 按钮为「允许并打开」与「拒绝」；默认焦点在「拒绝」，`Esc` / 关闭对话框等同拒绝。
2. 拒绝 → `PLUGIN_TRUST_DENIED`：不创建窗口、不执行任何插件代码；已下载的包可保留在缓存中，但不得加载。客户端**可以**提供「不再提示此频道的该插件」，仅抑制入口提示，不构成授权。
3. 允许后才创建 `wry` 窗口；对话框打开期间插件**不得**有任何代码运行。
4. 对话框不得被插件内容遮挡或伪造：它是宿主原生窗口，且插件窗口无法创建模态或置顶窗口。

### 9.3 信任记录

批准后宿主持久化信任记录，键为 `(服务端源, plugin id)`（用户自行安装的插件以 `local` 代替服务端源）：

```json
{ "serverOrigin": "https://voice.example.com", "pluginId": "community.soundboard", "version": "0.1.0",
  "keyId": "sha256:…", "signatureStatus": "verified", "packageSource": "registry:https://rushhush.github.io/rushhush-plugins/index.json",
  "grantedPermissions": ["voice.state", "channel.read", "storage.kv", "ui.slots"], "approvedAt": "2026-12-23T12:00:00Z" }
```

用户可在「设置 → 插件管理」查看与撤销信任记录；撤销即关闭对应窗口（`permission_revoked`）并删除记录。

### 9.4 重新确认触发条件

| 触发条件 | 是否重新弹窗 | 说明 |
| :--- | :---: | :--- |
| 无信任记录（首次打开，或在另一服务器上打开同一插件） | ✅ | 信任按 `(serverOrigin, pluginId)` 隔离 |
| 同一服务器另一频道的同插件，且权限 / 签名 / 来源均未变化 | ❌ | 复用该服务器上的信任记录（频道上下文仍切换至当前声明频道） |
| **权限升级**：新版本已签名清单的权限 ⊄ 已批准集合 | ✅ | 高亮新增权限 |
| 权限减少或不变的版本更新 | ❌ | 静默更新记录（授权集合随之缩小） |
| **签名公钥变化**：签名 `keyId` ≠ 记录 `keyId`（含密钥轮换） | ✅ | 显示新旧签名者 |
| **签名状态降级**：`verified` → `untrusted` / `unsigned` | ✅ | 仅开发者模式可达，并持续显示风险徽标 |
| **包来源变化**：生效插件库 URL、`downloadUrl` 主机或包来源类别变化 | ✅ | 防止服务端切换到不同分发源 |
| 用户撤销了信任记录 / 清除插件数据 | ✅ | — |
| 签名公钥被吊销 | — | 直接 `PLUGIN_SIGNATURE_KEY_REVOKED` 拒绝，不弹窗、开发者模式也不放行 |
| 声明不一致 / `kind` 非 `web-extension` | — | 直接拒绝（`PLUGIN_ROOM_DECLARATION_MISMATCH` / 条目被忽略），不弹窗 |

---

## 10. 错误码速查

完整表见 [`error-codes.md`](./error-codes.md)「插件 Bridge 与房间插件错误」；包、签名与插件库错误沿用 docs#1。

| 场景 | 错误码 |
| :--- | :--- |
| Bridge 信封非法 / 握手前调用 / 未知方法 / 参数非法 | `PLUGIN_BRIDGE_BAD_MESSAGE` / `PLUGIN_BRIDGE_NOT_READY` / `PLUGIN_BRIDGE_UNKNOWN_METHOD` / `PLUGIN_BRIDGE_INVALID_PARAMS` |
| 权限未授予 | `PLUGIN_BRIDGE_PERMISSION_DENIED` |
| 上下文缺失 / 超时 / 取消 / 限流 / 超限 | `PLUGIN_BRIDGE_UNAVAILABLE` / `PLUGIN_BRIDGE_TIMEOUT` / `PLUGIN_BRIDGE_CANCELLED` / `PLUGIN_BRIDGE_RATE_LIMITED` / `PLUGIN_BRIDGE_PAYLOAD_TOO_LARGE` |
| 存储配额 / 网络策略拒绝 / 网络失败 / 宿主错误 | `PLUGIN_BRIDGE_STORAGE_QUOTA` / `PLUGIN_BRIDGE_NET_BLOCKED` / `PLUGIN_BRIDGE_NET_FAILED` / `PLUGIN_BRIDGE_HOST_ERROR` |
| 服务端拒绝非 `web-extension` 房间插件 | `PLUGIN_ROOM_KIND_FORBIDDEN`（400） |
| `roomPlugins` 格式 / 重复 / 数量 / 索引校验失败 | `PLUGIN_ROOM_PLUGINS_INVALID`（400） |
| 下载的包与 `roomPlugins` 声明不一致 | `PLUGIN_ROOM_DECLARATION_MISMATCH` |
| 用户拒绝信任确认 | `PLUGIN_TRUST_DENIED` |
| `web-extension` 清单含 sidecar 专属权限 | `PLUGIN_MANIFEST_INVALID` |

---

## 11. 样例与校验

```text
specs/fixtures/plugin-v2/
├── bridge-message/{valid,invalid}/            # request / response / event 正反例（含越权方法、http URL、错误码格式、主题变量缺失等）
└── room-plugins/{valid,invalid,invalid-semantic}/   # 含 kind=sidecar/wasm/audio-dsp、可执行字段、sidecar 专属权限、file:/javascript: 下载、重复 id
```

```bash
python scripts/validate_plugin_specs.py   # CI 同款；安装 PyYAML 后额外校验 openapi.yaml 与 JSON Schema 一致
```

---

## 12. 版本与演进

- `rhb` / `bridgeVersion` 为 Bridge 破坏性变更的唯一开关；新增方法、事件、可选参数字段或主题变量属于**增量**，不提升版本，但必须同步更新本文、Schema 与样例（CI 会检查目录一致性）。宿主对未知方法返回 `PLUGIN_BRIDGE_UNKNOWN_METHOD`，SDK 据此做能力探测。
- 新增权限必须先进入 docs#1 权限白名单（随新的清单 `apiVersion` 发布），再在本文映射方法。
- **保留项**：部分授权与运行期逐项授权 UI、Web（`iframe`）与移动端 WebView 的传输绑定、`theme.changed` 的浅色主题、媒体类接口（**永不**向 WebView 暴露麦克风或实时音频采集；可选短音频注入仅限默认关闭的宿主原生 `voice.playClip`）。
