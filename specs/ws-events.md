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
| `auth.hello` | `{ accessToken, platform, supportsEasyTierP2p, privacyRelayOnly, capabilities? }` | 首帧认证与动态能力上报（`capabilities?: string[]`，如 `["voice.opus", "mesh.easytier", "game.lan"]`；服务端将 `supportsEasyTierP2p == true` 或 `capabilities` 含 `"mesh.easytier"` 统一判定为具备 P2P 能力） |
| `session.capabilities_update` | `{ capabilities }` | 运行期插件热启停/崩溃时动态更新客户端能力（`capabilities: string[]`）；服务端同步更新 `client.capabilities`、`supportsP2P` 与 `VoiceMemberState`，若在语音频道中则立即执行 `evaluateTransport` 重评估并按需下发 `transport.switch` |
| `sys.ping` | `{ clientTs }` | 心跳 |
| `voice.update_state` | `{ channelId, muted?, deafened?, selfSpeaking?, audioTier?, audioBitrateKbps? }` | 更新本地静音/闭麦状态或个人实时发送音质档位与码率（支持局部字段更新，未传入字段保持原值） |
| `voice.transport_status` | `{ channelId, activeTransport, peerRtts?, relayUsed }` | 上报当前实际传输路径与 RTT（每 5–10s 或变化时） |
| `voice.request_transport` | `{ channelId, preferredMode?, privacyRelayOnly? }` | 用户手动切换（`auto`/`server`/`p2p`/`sfu`/`p2p_direct`/`p2p_relayed`）或上报隐私开关变更，服务端重新评估并按需下发 `transport.switch` |
| `sfu.offer` | `{ channelId, sdp }` | 客户端发送 WebRTC SDP Offer（初始入房协商） |
| `sfu.answer` | `{ channelId, sdp }` | 客户端回应服务端重协商 Offer |
| `sfu.candidate` | `{ channelId, candidate }` | 客户端发送 Trickle ICE Candidate |
| `sfu.leave` | `{ channelId }` | 客户端主动关闭 SFU PeerConnection |

## 5. 服务端 → 客户端事件

| `type` | `payload` 字段 | 说明 |
| :--- | :--- | :--- |
| `sys.pong` | `{ clientTs, serverTs }` | 心跳响应 |
| `sys.error` | `{ refId?, code, message }` | 统一错误响应（参见 `error-codes.md`） |
| `session.snapshot` | `{ serverInfo, me, channels, onlineUsers, voiceStates }` | 认证成功后的全量状态快照；`channels[]` 为 `Channel`（含频道级 `roomPlugins`，仅 `web-extension`，见 [`plugin-bridge-sdk.md`](./plugin-bridge-sdk.md) §8），`serverInfo` 含 `pluginRegistryUrl` / `pluginTrustedKeys` |
| `presence.updated` | `{ userId, status, user? }` | 用户上线/离线/资料变化（管理员通过 `PATCH /admin/users/{userId}` 修改昵称、角色或封禁状态时同步广播；若改昵称且在语音频道中，同时触发 `voice.state_updated`） |
| `channel.created` | `{ channel }` | 管理员创建频道后向全员广播，Desktop / Web 客户端实时插入频道列表（`channel.roomPlugins` 只展示入口，不下载、不打开） |
| `channel.updated` | `{ channel }` | 管理员更新频道配置后向全员广播，客户端实时刷新名称/锁标/模式徽标；若正处于该语音频道，按 `audioProfile` 上限实时重新钳制发送码率并热切换降噪旁路（不断线）；`channel.roomPlugins` 为完整列表（整体替换），客户端关闭已被移除的房间插件窗口、对版本变化仅提示（见下方「房间插件同步原则」） |
| `channel.deleted` | `{ channelId }` | 管理员删除频道后向全员广播；若当前正处于该语音频道，客户端自动断开本地语音并重置通话态 |
| `voice.member_joined` | `{ channelId, member }` | 有成员进入语音频道（含 `virtualIpv4` / `audioPort` 供 P2P 寻址，隐私模式下隐藏直连字段） |
| `voice.member_left` | `{ channelId, userId, reason }` | 有成员离开/被踢 |
| `voice.state_updated` | `{ channelId, userId, displayName?, muted, deafened, serverMuted, activeTransport, rttMs?, audioTier?, audioBitrateKbps? }` | 成员语聊状态、路径与实时发送码率更新（支持同频道多码率共存展示） |
| `sfu.offer` | `{ channelId, sdp }` | 服务端下发重协商 Offer（新成员加入或离开） |
| `sfu.answer` | `{ channelId, sdp }` | 服务端回应客户端初始 Offer |
| `sfu.candidate` | `{ channelId, candidate }` | 服务端下发 Trickle ICE Candidate |
| `sfu.speakers` | `{ channelId, speakerIds }` | 当前活跃说话人列表（基于 RFC 6464 `ssrc-audio-level`，250ms 节流） |
| `sfu.error` | `{ channelId, message }` | 内嵌 SFU 协商错误 |
| `transport.switch` | `{ channelId, targetTransport, reason, rtc?, meshTicket? }` | 通知客户端无缝切换（如 `auto` 从 P2P 切回 SFU、管理员 `PATCH /channels/{channelId}` 修改策略，或客户端通过 `session.capabilities_update` 在通话中停用/崩溃/重启用 `mesh.easytier` 后触发重评估） |
| `mesh.ticket_rotated` | `{ channelId, meshTicket, reason }` | 踢人/封禁/过期后下发新密钥并触发重连 |
| `message.created` | `{ message }` | 新伴随文字消息（含 `pinned` 与 `attachments`） |
| `message.updated` | `{ message }` | 消息更新（如置顶/取消置顶变更） |
| `moderation.kicked` | `{ channelId, reason }` | 当前用户被踢出频道 |
| `moderation.moved` | `{ fromChannelId, toChannelId, channelId, userId, initialTransport, rtc, meshTicket? }` | 当前用户被移动到目标频道 |

> **频率控制**：活跃说话人（Speaking Ring）在 SFU 模式下由服务端读取 RTP RFC 6464 `ssrc-audio-level` 扩展并按 `250ms` 变化节流下发 `sfu.speakers`，在 P2P 模式下由客户端本地能量/VAD 自行渲染，避免无意义的高频广播。
>
> **频道配置实时同步原则**：管理员在 Desktop / Web 客户端或 Server Admin 修改频道配置后，服务端统一通过 `channel.updated` / `channel.deleted` 广播同步。频道密码变更仅对后续新加入成员生效，不会踢出当前已在房内的成员；`audioProfile`（四档频道最高音质上限 `low`/`voice`/`high`/`music`）变更由在线客户端实时重新钳制生效发送码率并按需热切换本地降噪/DSP 旁路而不断线；同一频道内允许不同成员以不同码率共存；若当前所处语音频道被删除，客户端在收到 `voice.member_left`（`reason: "channel_deleted"`）或 `channel.deleted` 后自动清理本地音频会话并回到未通话状态。
>
> **房间插件同步原则（Phase 2B）**：频道级 `roomPlugins` 随 `Channel` 对象经 `session.snapshot` / `channel.created` / `channel.updated` 下发（不另设事件），每次均为该频道的**完整列表**。条目只允许沙箱 `kind: web-extension`，客户端**必须**忽略任何其它 `kind` 的条目；收到新声明时客户端只展示入口，**禁止**在用户点击前下载或执行，首次打开前必须弹出信任与权限确认框。条目被移除时客户端以 `bridge.closing`（`reason: "room_plugin_removed"`）关闭对应插件窗口；`version` / `keyId` / `downloadUrl` / `sha256` 变化时当前窗口继续运行，下次打开时重新验证并按需重新确认。完整规则见 [`plugin-bridge-sdk.md`](./plugin-bridge-sdk.md) §8–§9。
