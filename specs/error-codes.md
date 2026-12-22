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

## 子进程与传输层错误（含客户端本地诊断）

| 错误码 | HTTP / 域 | 说明 |
| :--- | :---: | :--- |
| `SFU_UNAVAILABLE` | 503 | 内置 `livekit-server` 未就绪或不可达 |
| `MESH_UNAVAILABLE` | 503 | 内置 `easytier-core` 引导节点未就绪或不可达 |
| `P2P_PROBE_TIMEOUT` | Client | EasyTier 打洞探测超时（`auto` 模式下会自动回退 SFU） |
| `P2P_SIDECAR_EXITED` | Client | 本地 `easytier-core` Sidecar 异常退出 |
| `AUDIO_DEVICE_ERROR` | Client | 麦克风或扬声器设备不可用/权限被拒绝 |
