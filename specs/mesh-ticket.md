# EasyTier MeshTicket 与原生 Opus-over-EasyTier 规范

## 1. 设计目标

1. **零手动配置**：客户端加入语音频道时由 `rushhush-server` 自动下发短期 `MeshTicket`，用户无需配置 EasyTier CLI 参数。
2. **默认完全自托管**：`bootstrapPeers` 默认指向当前实例内置的 `easytier-core` 引导/中继节点，不强制依赖任何第三方公共节点。
3. **免提权用户态传输**：桌面端与移动端默认不创建系统 TUN 网卡、不安装 Wintun 驱动、不申请 VPN 弹窗，避免与系统代理/游戏加速器冲突。
4. **频道隔离与即时吊销**：不同频道使用独立 `networkName` 与随机 `networkSecret`；踢人/封禁时立即轮换密钥。

## 2. `MeshTicket` 数据结构

```json
{
  "version": 1,
  "networkName": "rh-s01-ch_01j8abc",
  "networkSecret": "base64url-32-bytes-random-secret",
  "keyRevision": 3,
  "bootstrapPeers": [
    "udp://voice.example.com:11010",
    "tcp://voice.example.com:11010"
  ],
  "virtualIpv4": "10.144.12.5/24",
  "audioPort": 19100,
  "relayOnly": false,
  "expiresAt": "2026-12-22T14:00:00Z"
}
```

| 字段 | 说明 |
| :--- | :--- |
| `networkName` | 频道级隔离网络名，格式 `rh-<randomServerId>-<channelId>`（`serverId` 为 12 位随机串，防猜测前缀） |
| `networkSecret` | 服务端 CSPRNG 生成的 256-bit 随机密钥，严禁长期硬编码 |
| `keyRevision` | 密钥版本号；每次踢人/封禁/定时轮换时 `+1` |
| `bootstrapPeers` | 私有引导/中继地址列表（默认来自本实例 `easytier-core`） |
| `virtualIpv4` | 服务端分配的频道内唯一虚拟地址（默认网段 `10.144.0.0/16`，按频道划分子网） |
| `audioPort` | 该客户端在 EasyTier 网络内监听的音频数据端口 |
| `relayOnly` | 若为 `true`，客户端禁止直连打洞，强制经私有节点中继（用于隐藏公网 IP） |
| `privateMode` | 固定为 `true`，映射 EasyTier `--private-mode true`，拒绝未知握手 |
| `expiresAt` | 票据有效期（默认 `1h`，活跃通话中临期自动刷新） |

## 3. 避开 `--no-tun` 出站限制的用户态方案

EasyTier 标准 `--no-tun` 模式允许通过虚拟 IP 入站访问，但普通 OS Socket 无法直接经系统路由表主动向虚拟 IP 出站。本方案采用以下统一架构：

- **Desktop（Tauri v2 Sidecar）**：Rust 主进程托管独立 `easytier-core` 进程，通过其本地端口转发 / 用户态代理映射机制，为每个同频道 Peer 绑定一对本地回环 UDP 端点（`127.0.0.1:<localPort>` -> `<peerVirtualIp>:<peerAudioPort>`），音频引擎只向本地回环端口收发加密数据包，**完全无需系统 TUN 或管理员权限**。
- **Mobile（Flutter 动态库）**：通过 `libeasytier_ffi.so` / `EasyTier.framework` 在进程内启动无 TUN 实例并执行同样的用户态转发绑定。
- **Server（内置引导节点）**：`easytier-core` 仅以无 TUN 引导/中继角色运行（容器/主机均无需特权模式），负责帮助客户端发现地址、打洞及中继兜底。
- **可选扩展（Phase 4）**：仅当用户在桌面端显式勾选「开启虚拟局域网联机（TUN）」时，才拉起提权后的 TUN 网卡与 Wintun 驱动。

## 4. 原生 Opus-over-EasyTier 音频包头（草案 v1）

所有语音数据已由 EasyTier 隧道层加密（WireGuard / AES-GCM）。应用层采用极简 16 字节定长包头 + Opus 帧 payload：

```text
 0                   1                   2                   3
 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|Ver(4)|Type(4) |    Flags(8)   |          Sequence(16)         |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|                         Timestamp(32)                         |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|                        SenderHash(32)                         |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|                        KeyRevision(16)        |   Length(16)  |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|                         Opus Payload ...                      |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
```

- `Ver`：`1`
- `Type`：`0` = Opus 音频帧，`1` = DTX 心跳/静音，`2` = Probe Ping，`3` = Probe Pong（用于测 RTT 与判断是否升级直连）
- `Flags`：bit0 = `SPEAKING`（VAD 指示），bit1 = `STEREO`（音乐模式），bit2 = `FEC_PRESENT`
- `Sequence`：递增包序（用于自适应 Jitter Buffer 乱序重排与丢包统计）
- `Timestamp`：48kHz 采样时钟递增时间戳（20ms 帧 = `+960`）
- `SenderHash`：发送方 `userId` 的 32-bit FNV/CRC 短哈希（校验与去重）
- `KeyRevision`：对应 `MeshTicket.keyRevision`，丢弃旧密钥版本的残留包
- `Length`：Opus Payload 字节数

## 5. 密钥轮换与踢人流程

1. 管理员调用 `POST /api/v1/moderation/kick`（或定时轮换触发）。
2. 服务端先将目标用户移出频道内存态，发送 `moderation.kicked` 并吊销其 `rtcToken`。
3. 服务端生成新 `networkSecret`（`keyRevision + 1`），通过 WS 向剩余成员广播 `mesh.ticket_rotated`。
4. 剩余成员平滑重建/更新本地 EasyTier 实例网络密钥（若短暂断连，自动经 `SFU` 兜底），旧成员无法再通过原密钥直连。

## 6. 无需修改 EasyTier 源码的房间级可见性隔离

通过组合 EasyTier 原生参数，服务端只需运行 **1 个 `easytier-core` 进程**即可让所有房间严格互不可见：

```bash
easytier-core \
  -p "tcp://0.0.0.0:11010" \
  --relay-network-whitelist "rh-<randomServerId>-*" \
  --relay-all-peer-rpc
```

- **一房一网**：每个语音频道使用独立的 `network_name` + 随机 `network_secret`；不同房间的节点彼此**无法发现 Peer 列表、无法打洞、流量绝不互通**。
- **单节点防白嫖**：`--relay-network-whitelist` 原生支持 `*` 通配符；若需更严格隔离，可切换为 `exact` 模式，由服务端在创建/销毁频道时动态写入精确网络名列表（去掉 `*`）并热更新。
- **客户端强制私有模式**：所有客户端启动参数默认附带 `--private-mode true`。
- **切房同步**：用户切换语音频道时，客户端销毁旧房间实例并使用新房间的 `MeshTicket` 重连。

## 7. 游戏局域网联机扩展（仅 Server Admin / Desktop / Mobile）

Web 浏览器沙箱不支持 TUN 驱动与原生 UDP 打洞，因此**游戏联机配置仅在服务端管理端、Desktop 与 Mobile 端开放**。

- **默认跟随语音频道**：联机网络同样按房间隔离（默认复用当前语音频道网络，或使用独立前缀 `rhg-<randomServerId>-<channelId>`），进房即组网，离房即断开。
- **并发语音 + 独立联机房（可选）**：EasyTier 原生支持单进程多配置（`-c voice.toml -c game.toml`），可在不修改源码的情况下同时加入语音频道与独立游戏联机网络。
- **常用联机参数**：`cidr`（默认 `10.144.20.0/24`）、`mtu`（`1380`）、`dhcp`、`kcpProxy`、`latencyFirst`、`subnetProxies`（白名单私服网段）、`portForwards`（免 TUN 辅助转发）。
