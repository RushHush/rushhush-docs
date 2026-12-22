# WebSocket 信令协议规范（`/ws`）

## 1. 连接与认证

- 连接地址：`wss://<host>/ws`（内网无 TLS 时 `ws://<host>:8080/ws`）。
- **认证首帧（推荐，避免 Token 留在 URL 日志中）**：连接建立后 5 秒内客户端必须发送 `auth.hello`，否则服务端以关闭码 `4001` 断开。
- 认证通过后服务端立刻下发 `session.snapshot`，包含当前全量频道、在线用户、各语音频道成员与自身状态。

## 2. 统一消息信封

```json
{
  "id": "01J...",
  "type": "voice.state_updated",
  "ts": 1766400000000,
  "seq": 42,
  "payload": {}
}
```

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `string` | ULID，用于幂等去重与请求-响应关联 |
| `type` | `string` | 事件名称，格式 `<domain>.<event>` |
| `ts` | `integer` | Unix 毫秒时间戳 |
| `seq` | `integer?` | 服务端下发事件递增序号（便于断线检测缺口） |
| `payload` | `object` | 事件体（`camelCase`） |

## 3. 心跳与重连

- 客户端每 `15s` 发送 `sys.ping`，服务端回复 `sys.pong`（带服务端时间用于粗略 RTT 参考）。
- 连续 `45s` 未收到客户端帧，服务端关闭连接并清理临时语音频道成员态（预留 `10s` 宽限期防抖）。
- 客户端断线采用指数退避重连（`0.5s -> 1s -> 2s -> 4s -> 8s -> max 15s` + 抖动），重连后重新发送 `auth.hello` 获取最新 `session.snapshot`。

## 4. 客户端 → 服务端事件

| `type` | `payload` 字段 | 说明 |
| :--- | :--- | :--- |
| `auth.hello` | `{ accessToken, platform, supportsEasyTierP2p, privacyRelayOnly }` | 首帧认证与能力上报 |
| `sys.ping` | `{ clientTs }` | 心跳 |
| `voice.update_state` | `{ channelId, muted, deafened, selfSpeaking? }` | 更新本地静音/闭麦状态 |
| `voice.transport_status` | `{ channelId, activeTransport, peerRtts?, relayUsed }` | 上报当前实际传输路径与 RTT（每 5–10s 或变化时） |
| `voice.request_transport` | `{ channelId, preferredMode }` | 用户手动切换或上报隐私开关变更 |
| `rtc.request_refresh` | `{ channelId }` | 临近过期时请求刷新 `rtcToken` / `meshTicket` |

## 5. 服务端 → 客户端事件

| `type` | `payload` 字段 | 说明 |
| :--- | :--- | :--- |
| `sys.pong` | `{ clientTs, serverTs }` | 心跳响应 |
| `sys.error` | `{ refId?, code, message }` | 统一错误响应（参见 `error-codes.md`） |
| `session.snapshot` | `{ serverInfo, me, channels, onlineUsers, voiceStates }` | 认证成功后的全量状态快照 |
| `presence.updated` | `{ userId, status, user? }` | 用户上线/离线/资料变化 |
| `channel.created` / `updated` / `deleted` | `{ channel }` / `{ channelId }` | 频道变更 |
| `voice.member_joined` | `{ channelId, member }` | 有成员进入语音频道（含 `virtualIpv4` / `audioPort` 供 P2P 寻址，隐私模式下隐藏直连字段） |
| `voice.member_left` | `{ channelId, userId, reason }` | 有成员离开/被踢 |
| `voice.state_updated` | `{ channelId, userId, muted, deafened, serverMuted, activeTransport, rttMs? }` | 成员语聊状态与路径更新 |
| `transport.switch` | `{ channelId, targetTransport, reason, rtc?, meshTicket? }` | 通知客户端无缝切换（如 `auto` 从 P2P 切回 SFU） |
| `mesh.ticket_rotated` | `{ channelId, meshTicket, reason }` | 踢人/封禁/过期后下发新密钥并触发重连 |
| `message.created` | `{ message }` | 新伴随文字消息 |
| `moderation.kicked` | `{ channelId, reason }` | 当前用户被踢出频道 |
| `moderation.moved` | `{ fromChannelId, toChannelId }` | 当前用户被移动到目标频道 |

> **频率控制**：高频音频电平（Speaking Ring）在 SFU 模式下由 LiveKit `AudioLevel` 扩展驱动，在 P2P 模式下由客户端本地能量/VAD 自行渲染，**不通过控制面 WS 高频广播**。
