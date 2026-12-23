# 统一错误码规范

REST API 响应格式：

```json
{
  "code": "CHANNEL_FULL",
  "message": "The voice channel has reached its user limit.",
  "details": {
    "userLimit": 10
  }
}
```

WebSocket 错误事件格式：`{ "type": "sys.error", "payload": { "refId": "...", "code": "...", "message": "..." } }`。

## 通用与认证错误

| 错误码 | HTTP | 说明 |
| :--- | :---: | :--- |
| `BAD_REQUEST` | 400 | 请求参数格式或取值非法 |
| `UNAUTHORIZED` | 401 | 缺少或无效的 Access / Refresh Token |
| `TOKEN_EXPIRED` | 401 | Token 已过期，请调用刷新接口 |
| `FORBIDDEN` | 403 | 权限不足 |
| `REGISTRATION_CLOSED` | 403 | 实例已关闭注册 |
| `INVITE_REQUIRED` | 403 | 当前实例要求填写有效邀请码 |
| `INVITE_INVALID` | 403 | 邀请码不存在、已过期或次数已用尽 |
| `GUEST_DISABLED` | 403 | 实例未开启访客模式 |
| `INVALID_CREDENTIALS` | 401 | 用户名或密码错误 |
| `USERNAME_TAKEN` | 409 | 用户名已被注册 |
| `RATE_LIMITED` | 429 | 请求过于频繁，请稍后重试 |
| `INTERNAL_ERROR` | 500 | 服务端内部错误 |

## 频道与语音错误

| 错误码 | HTTP | 说明 |
| :--- | :---: | :--- |
| `CHANNEL_NOT_FOUND` | 404 | 频道不存在 |
| `CHANNEL_PASSWORD_REQUIRED` | 403 | 频道受密码保护 |
| `CHANNEL_PASSWORD_INVALID` | 403 | 频道密码错误 |
| `CHANNEL_FULL` | 409 | 频道人数已达上限 |
| `CHANNEL_P2P_ONLY` | 403 | 频道设为纯 P2P 模式，当前客户端（如浏览器）不支持加入 |
| `NOT_IN_CHANNEL` | 409 | 当前未在该语音频道中 |
| `TARGET_NOT_IN_CHANNEL` | 404 | 目标成员不在指定频道 |

## 存储与附件错误

| 错误码 | HTTP | 说明 |
| :--- | :---: | :--- |
| `STORAGE_CONFIG_INVALID` | 400 | 控制面板提交的存储驱动名非法，或目标后端必填参数缺失 |
| `UNSUPPORTED_MEDIA_TYPE` | 400 | 扩展名不在白名单，或 Magic Bytes 校验不匹配 |
| `ATTACHMENT_NOT_READY` | 409 | 绑定消息或下载时附件仍处于 `pending` 状态 |
| `FILE_TOO_LARGE` | 413 | 声明大小或 `Stat` 实测大小超过 `storage.max_upload_mb` |
| `STORAGE_UNAVAILABLE` | 503 | 目标存储后端未配置、凭证失效或对象存储不可达 |

## 子进程与传输层错误（含客户端本地诊断）

| 错误码 | HTTP / 域 | 说明 |
| :--- | :---: | :--- |
| `SFU_UNAVAILABLE` | 503 | 内嵌 Pion WebRTC SFU 未启用或初始化失败 |
| `MESH_UNAVAILABLE` | 503 | 内置 `easytier-core` 引导节点未就绪或不可达 |
| `P2P_PROBE_TIMEOUT` | Client | EasyTier 打洞探测超时（`auto` 模式下会自动回退 SFU） |
| `P2P_SIDECAR_EXITED` | Client | 本地 `easytier-core` Sidecar 异常退出 |
| `AUDIO_DEVICE_ERROR` | Client | 麦克风或扬声器设备不可用/权限被拒绝 |

## 插件包、签名与插件库错误（Plugin V2）

> 规范性语义见 [`plugin-package-and-registry.md`](./plugin-package-and-registry.md) §4.5 / §8。**域**列：`Client` 为 Desktop 本地诊断（不经 HTTP）；`Server` 为 `rushhush-server` 同步/托管插件时的内部或管理接口错误，对外 REST 使用表中 HTTP 状态；两者出现场景相同时语义一致。

### 包结构与清单

| 错误码 | HTTP / 域 | 说明 |
| :--- | :---: | :--- |
| `PLUGIN_PACKAGE_INVALID` | 400 / Client | `.rhplugin` 不是合法 ZIP、缺少 `manifest.json` / `hashes.json`、含加密条目或不支持的压缩方法 |
| `PLUGIN_PACKAGE_UNSAFE_PATH` | 400 / Client | 条目路径非法（`..`、绝对路径、`\`、盘符、符号链接、重复或大小写冲突条目，Zip Slip） |
| `PLUGIN_PACKAGE_TOO_LARGE` | 413 / Client | 包体积、条目数、解压后总大小或压缩比超过限制（128 MiB / 4096 / 256 MiB / 100:1） |
| `PLUGIN_MANIFEST_INVALID` | 400 / Client | `manifest.json` 未通过 Schema、`kind` 条件约束或入口文件未登记于 `hashes.json` |
| `PLUGIN_API_VERSION_UNSUPPORTED` | 400 / Client | 清单 `apiVersion` 不是宿主支持的 `1` / `2` |
| `PLUGIN_HASHES_INVALID` | 400 / Client | `hashes.json` 未通过 Schema |
| `PLUGIN_FILE_SET_MISMATCH` | 400 / Client | 归档文件集合与 `hashes.json` 登记集合不一致（多出或缺失） |
| `PLUGIN_HASH_MISMATCH` | 400 / Client | 文件或整包 SHA-256 / 大小与 `hashes.json` 或 `index.json` 不符 |
| `PLUGIN_PLATFORM_UNSUPPORTED` | 409 / Client | 当前宿主端 / 操作系统 / 架构不在清单 `platforms` / `entrypoints` 之内 |
| `PLUGIN_VERSION_INCOMPATIBLE` | 409 / Client | 宿主版本低于 `minDesktopVersion` / `minServerVersion` |

### 签名与信任

| 错误码 | HTTP / 域 | 说明 |
| :--- | :---: | :--- |
| `PLUGIN_SIGNATURE_MISSING` | 403 / Client | 缺少 `signature.json`（仅开发者模式可放行） |
| `PLUGIN_SIGNATURE_INVALID` | 403 / Client | 签名文件格式非法、`keyId` 与 `publicKey` 不符，或 Ed25519 严格验签失败（含可延展签名） |
| `PLUGIN_SIGNATURE_UNTRUSTED_KEY` | 403 / Client | 签名公钥不在受信列表（官方内置 / 用户已确认的自定义源公钥）；开发者模式可放行但持续显示风险徽标 |
| `PLUGIN_SIGNATURE_KEY_REVOKED` | 403 / Client | 签名公钥已被吊销；**开发者模式也不放行** |
| `PLUGIN_TRUST_DENIED` | Client | 用户拒绝信任服务端下发的自定义插件库公钥 / 拒绝 `roomPlugins` 或 `web-extension` 首次打开信任确认（[`plugin-bridge-sdk.md`](./plugin-bridge-sdk.md) §9），插件绝不执行 |
| `PLUGIN_INDEX_MISMATCH` | 409 / Client | 已验签的包清单 / 签名与 `index.json` 条目（`id` / `version` / `kind` / `platforms` / `permissions` / `keyId`）不一致 |

### 插件库与下载

| 错误码 | HTTP / 域 | 说明 |
| :--- | :---: | :--- |
| `PLUGIN_REGISTRY_URL_INVALID` | 400 / Client | 插件库 URL 非法（非 `https://`，且不满足 `localhost` / 私有 IP / 开发者模式例外） |
| `PLUGIN_REGISTRY_UNAVAILABLE` | 502 / Client | 插件库不可达、超时或返回非 2xx（沿用最近缓存并标记可能过期） |
| `PLUGIN_REGISTRY_INDEX_INVALID` | 502 / Client | `index.json` 未通过 Schema / 语义规则（重复 `(id, version)`、`updatedAt` 回退等），不得覆盖上次有效缓存 |
| `PLUGIN_REGISTRY_SCHEMA_UNSUPPORTED` | 502 / Client | `index.json` 的 `schemaVersion` 宿主不支持 |
| `PLUGIN_NOT_FOUND` | 404 / Client | 插件库中不存在所请求的 `id` / `version`，或已 `yanked` 且无可用候选 |
| `PLUGIN_DOWNLOAD_FAILED` | 502 / Client | `.rhplugin` 下载失败（非 2xx、连接中断、超限或重定向降级） |

## 插件 Bridge 与房间插件错误（Plugin V2 · Phase 2B）

> 规范性语义见 [`plugin-bridge-sdk.md`](./plugin-bridge-sdk.md) §3.7 / §8 / §10。**域**列：`Bridge` 为 Desktop 宿主经 `RushHushPluginBridge` 返回给 `web-extension` 页面的 `error.code`（不经 HTTP；宿主代理服务端 REST 时，服务端错误码原样透传）；`Server` 为 `rushhush-server` REST 响应；`Client` 为 Desktop 本地诊断。

### 频道 `roomPlugins`

| 错误码 | HTTP / 域 | 说明 |
| :--- | :---: | :--- |
| `PLUGIN_ROOM_KIND_FORBIDDEN` | 400 / Server | `POST /channels` / `PATCH /channels/{channelId}` 的 `roomPlugins` 条目 `kind` 缺失或不是 `web-extension`（`sidecar` / `wasm` / `audio-dsp` / 可执行声明），或插件库索引显示该插件不是仅 `desktop` 的 `web-extension`；`details: { index, kind?, field? }` |
| `PLUGIN_ROOM_PLUGINS_INVALID` | 400 / Server | `roomPlugins` 未通过 Schema、同频道 `id` 重复、超过 8 项、分类频道声明插件，或（插件库缓存有效时）`(id, version)` 不存在 / 已撤回 / `permissions` / `keyId` 与索引不符；`details: { index, field }` |
| `PLUGIN_ROOM_DECLARATION_MISMATCH` | Client | 已验签的包与 `roomPlugins` 声明不一致（`id` / `version` / `kind` / `platforms` / `permissions` / `keyId`），拒绝打开 |

### `RushHushPluginBridge`

| 错误码 | 域 | 说明 |
| :--- | :---: | :--- |
| `PLUGIN_BRIDGE_BAD_MESSAGE` | Bridge | 信封未通过 Schema（`rhb` / `type` / `id` / `timeoutMs`）、插件发送了 `response` / `event`，或在途请求 `id` 重复 |
| `PLUGIN_BRIDGE_NOT_READY` | Bridge | 握手（`host.getContext`）完成前调用其它方法 |
| `PLUGIN_BRIDGE_UNKNOWN_METHOD` | Bridge | 方法不在目录中（含 `ipc.*` 等 `sidecar` 专属能力） |
| `PLUGIN_BRIDGE_INVALID_PARAMS` | Bridge | 参数未通过方法 Schema 或语义校验（如 `ui.updateSlot` 槽位未在清单声明） |
| `PLUGIN_BRIDGE_PERMISSION_DENIED` | Bridge | 方法所需权限不在用户批准的授权集合中 |
| `PLUGIN_BRIDGE_UNAVAILABLE` | Bridge | 前置上下文缺失（无上下文频道、与服务端断开等），可重试 |
| `PLUGIN_BRIDGE_TIMEOUT` | Bridge | 请求超过 SDK `timeoutMs` 或宿主方法上限 |
| `PLUGIN_BRIDGE_CANCELLED` | Bridge | 请求被 `bridge.cancel` / `AbortSignal` 取消，或窗口正在关闭 |
| `PLUGIN_BRIDGE_RATE_LIMITED` | Bridge | 超出每窗口在途上限（32）或方法限流；`details.retryAfterMs` |
| `PLUGIN_BRIDGE_PAYLOAD_TOO_LARGE` | Bridge | 消息（插件→宿主 2 MiB）、`net.fetch` 请求体（1 MiB）或响应体（4 MiB）超限 |
| `PLUGIN_BRIDGE_STORAGE_QUOTA` | Bridge | `storage.kv` 单值 64 KiB / 命名空间 1 MiB / 1024 键配额超限 |
| `PLUGIN_BRIDGE_NET_BLOCKED` | Bridge | `net.fetch` 被策略拒绝：非 `https`、目标为回环 / 私网 / 链路本地地址、`https→http` 重定向、禁用请求头 |
| `PLUGIN_BRIDGE_NET_FAILED` | Bridge | `net.fetch` 网络层失败（DNS / TLS / 连接中断）；HTTP 4xx/5xx 不属于此错误 |
| `PLUGIN_BRIDGE_HOST_ERROR` | Bridge | 宿主内部错误 |
