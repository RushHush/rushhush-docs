# RushHush 无 Docker 自托管部署指南

## 1. 发行包内容

每个平台的发布包解压后包含以下文件，**无需安装 Docker、Nginx、Caddy、coturn、PostgreSQL 或 Redis**：

```text
rushhush-server/
├── rushhush-server         # Go 主进程（API + WSS + 内嵌 Web 前端 + Supervisor + SQLite）
├── livekit-server          # 内置 WebRTC SFU（含 STUN/TURN）
├── easytier-core           # 内置 EasyTier 私有引导/中继节点（无 TUN）
├── config.example.yaml     # 配置模板
├── THIRD_PARTY_NOTICES.md  # LGPL-3.0 / Apache-2.0 开源声明与替换说明
└── data/                   # 首次启动自动创建
```

## 2. 快速启动

```bash
# Linux / macOS
tar -xzf rushhush-server-linux-amd64.tar.gz
cd rushhush-server
cp config.example.yaml config.yaml
# 按需编辑 public_url / tls.mode / tls.domain
./rushhush-server doctor    # 自检公网 IP、端口占用与证书
./rushhush-server           # 启动主进程并自动拉起 livekit-server 与 easytier-core
```

```powershell
# Windows (PowerShell)
Expand-Archive rushhush-server-windows-amd64.zip -DestinationPath .\rushhush-server
cd .\rushhush-server
Copy-Item config.example.yaml config.yaml
.\rushhush-server.exe doctor
.\rushhush-server.exe
```

## 3. 同域路由与端口映射清单

### 默认同域路由（无需 Nginx / CORS）
- `/` — `rushhush-web`（普通成员 / 访客客户端，已内嵌于 `rushhush-server`）
- `/admin` — 服务端管理控制台（可在 `config.yaml` 中限制仅内网访问）
- `/api/v1/*` — 控制面 REST API
- `/ws` — WebSocket 信令

### 防火墙与端口映射

| 端口 | 协议 | 所属组件 | 是否必需 | 说明 |
| :--- | :--- | :--- | :---: | :--- |
| `80` / `443` | TCP | `rushhush-server`（`certmagic`） | 公网推荐 | 自动申请 Let's Encrypt HTTPS 与 WSS |
| `8080` | TCP | `rushhush-server` | 无 TLS / 内网 | 挂前置反代时可改为 `127.0.0.1:8080` |
| `7881` | TCP | `livekit-server` | 建议开放 | WebRTC TCP 回退 |
| `7882` | UDP | `livekit-server` | **必需** | WebRTC UDP Mux 媒体端口（若走 SFU） |
| `3478` / `5349` | UDP / TCP | `livekit-server`（内置 TURN） | 建议开放 | 严格防火墙/对称 NAT 兜底 |
| `11010` | TCP + UDP | `easytier-core` | **必需** | EasyTier 私有引导、打洞与中继（单进程 `--relay-network-whitelist` 按房间隔离） |
| `11011` | TCP（WS） | `easytier-core` | 可选 | 受限网络经 `443` 反代穿透 |

> 注意：若使用 Cloudflare 域名解析，请将该子域名设为**灰云（DNS Only）**，否则免费代理会拦截 UDP 媒体流量。

## 4. 注册为系统服务

```bash
./rushhush-server service install
./rushhush-server service start
./rushhush-server service status
```

- Linux：生成并启用 `systemd` unit。
- Windows：注册为 Windows Service。
- macOS：生成 `launchd` plist。

## 5. 备份与升级

- **备份**：只需定期备份 `config.yaml` 与 `data/` 目录（含 SQLite 数据库、自动生成的密钥 `secrets.json`、证书与上传附件）。
- **升级**：停止服务后替换 `rushhush-server`、`livekit-server`、`easytier-core` 二进制并重新启动；也可按 LGPL-3.0 要求单独替换兼容版本的 `easytier-core`。
