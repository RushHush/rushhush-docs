# 多存储后端、控制面板配置、客户端直传与附件收发方案规范

> 本文档为独立设计规范，供主会话按阶段直接落地实现，不修改既有 `openapi.yaml`、`error-codes.md`、`ws-events.md` 或 `ui-spec.md`。实现完成后再按文末 Phase D 同步契约文档。

---

## 1. 背景与现状

### 1.1 当前已实现能力

| 端 | 现状 |
| --- | --- |
| **Server (`rushhush-server`)** | 已实现两步式本地附件上传：`POST /api/v1/channels/{channelId}/attachments`（单文件 ≤ 10MB，白名单 `png/jpg/jpeg/gif/webp/txt/pdf/zip`），文件落盘 `data/uploads/`，通过 `GET /api/v1/attachments/{attachmentId}` 输出；SQLite `attachments` 表保存元数据，`att.URL` 动态生成为 `"/api/v1/attachments/" + att.ID`。 |
| **Admin Console (`rushhush-web`)** | `AdminConsole.tsx` 已支持在 `/admin` 控制台动态管理实例设置与 `game_lan`（持久化到 SQLite `server_settings` 表）；暂未提供文件与对象存储配置页。 |
| **Web (`rushhush-web`)** | `ClientWorkspace.tsx` 已实现附件上传、图片灯箱预览与文件下载卡片；暂缺少上传进度条、剪贴板粘贴图片、拖拽上传和缩略图参数。 |
| **Desktop (`rushhush-desktop`)** | 基于 Rust `iced 0.14`，目前仅支持纯文本消息：`src-tauri/Cargo.toml` 中 `reqwest` 未开启 `"multipart"`，`iced` 使用 `"image-without-codecs"`，`api_client.rs` 的 `ChatMessage` 缺少 `attachments` 字段。 |
| **Mobile (`rushhush-mobile`)** | 后续按本文档统一 API 契约接入。 |

### 1.2 设计目标

1. **默认内置三种存储后端**：开箱即用支持 **`local`（本地存储，默认零配置）**、**`aliyun_oss`（阿里云 OSS）** 和 **`s3`（S3 兼容存储：AWS S3 / Cloudflare R2 / MinIO / 腾讯云 COS 等）**。
2. **控制面板可视化配置与热切换**：管理员可在 `/admin` 控制面板中分别配置三种后端的参数、执行连通性探测并热切换当前写入后端，无需重启服务；切换后历史各后端附件仍可正常读取。
3. **客户端直传第三方对象存储**：支持 Presigned PUT 与阿里云 OSS `PostObject` Policy，服务端不中转大文件流量，且绝不向客户端泄露永久 AK/SK。
4. **向后兼容与多后端共存**：历史 `local` 附件与新增 `aliyun_oss` / `s3` 附件通过稳定逻辑 URL `/api/v1/attachments/{attachmentId}` 透明路由读取。
5. **凭证安全**：持久化到数据库的云端 AK/SK 静态加密存储（AES-256-GCM），管理接口脱敏返回，审计日志禁止记录密钥明文。
6. **客户端体验补齐**：补齐 Desktop 图片与文件收发能力，并增强 Web 端上传进度、粘贴截图、拖拽上传与缩略图加载。

---

## 2. 整体架构与数据流

核心原则：**控制面（RushHush Server）与数据面（Local / Object Storage）分离**。

- 控制面负责鉴权、参数校验、元数据持久化、预签名签发、上传确认校验、逻辑 URL 路由以及 `/admin` 运行时配置热重载（`Registry.Reload`）。
- 数据面负责二进制对象存取；`direct` 模式下客户端直接与对象存储交互，`proxy` 模式下仍由服务端流式中转。

```mermaid
sequenceDiagram
    participant C as Client (Web / Desktop / Mobile)
    participant S as RushHush Server
    participant DB as SQLite (attachments / server_settings)
    participant O as Object Storage (Local / Aliyun OSS / S3)

    Note over C,O: 上传流程（presign 统一分流）
    C->>S: POST /api/v1/channels/{channelId}/attachments/presign
    alt mode == "direct" (aliyun_oss / s3 且开启 direct_upload)
        S->>DB: 插入记录 (status='pending', storage_backend='aliyun_oss'|'s3')
        S-->>C: { mode: "direct", attachmentId, method, uploadUrl, headers/formFields, expiresAt }
        C->>O: HTTP PUT / POST (直传文件，前端上报进度)
        O-->>C: 200 OK / 204 No Content
        C->>S: POST /api/v1/channels/{channelId}/attachments/{attachmentId}/complete
        S->>O: Stat(key) + OpenRange(key, 0, 512)
        S->>S: 校验大小与 Magic Bytes
        S->>DB: 更新 status='ready'，写入实测 size / content_type / is_image
        S-->>C: Attachment JSON (含 url: /api/v1/attachments/{id})
    else mode == "proxy" (local 或 direct_upload=false)
        S-->>C: { mode: "proxy", uploadUrl: "/api/v1/channels/{channelId}/attachments" }
        C->>S: POST /api/v1/channels/{channelId}/attachments (multipart)
        S->>O: Put(key, reader, size, contentType)
        S->>DB: 插入记录 (status='ready', storage_backend)
        S-->>C: Attachment JSON
    end

    C->>S: POST /api/v1/channels/{channelId}/messages { content, attachmentIds }
    S->>DB: 校验 status='ready' 且未绑定，事务内回写 message_id
    S-->>C: Message JSON

    Note over C,O: 下载流程（稳定逻辑 URL 路由）
    C->>S: GET /api/v1/attachments/{attachmentId}[?thumb=1]
    S->>DB: 查询 storage_backend, storage_name, content_type, filename
    alt storage_backend == "local"
        S->>O: Open(key)
        S-->>C: 200 OK 流式响应 (nosniff / 非图片 attachment)
    else storage_backend == "aliyun_oss" | "s3"
        S->>O: PresignDownload(key, opts)
        S-->>C: 302 Found -> 短时效预签名 URL (Cache-Control: private, no-store)
        C->>O: GET 预签名 URL
    end
```

---

## 3. 服务端存储后端抽象 (`rushhush-server/internal/blobstore/`)

### 3.1 目录结构

```text
rushhush-server/internal/blobstore/
├── store.go       # BlobStore 接口、通用数据结构、ProbeResult 与错误定义
├── registry.go    # 线程安全多后端注册、热重载 (Reload)、路由 (Active/Get) 与 Probe 探测
├── crypto.go      # 凭证 AES-256-GCM 静态加解密（基于 data_dir/secrets.json 派生密钥）
├── local.go       # 内置驱动 1：本地磁盘存储（local，兼容既有 data/uploads/）
├── aliyun_oss.go  # 内置驱动 2：阿里云 OSS（aliyun_oss，Region 自动推导 + PUT/PostObject + x-oss-process）
└── s3.go          # 内置驱动 3：S3 兼容存储（s3，aws-sdk-go-v2：AWS S3 / R2 / MinIO / 腾讯云 COS / Ceph RGW）
```

### 3.2 `BlobStore` 接口定义

```go
package blobstore

import (
	"context"
	"io"
	"time"
)

type ObjectInfo struct {
	Key         string
	Size        int64
	ContentType string
	ETag        string
	ModTime     time.Time
}

type PresignUploadReq struct {
	Key         string
	ContentType string
	Size        int64
	TTL         time.Duration
}

type PresignUploadResp struct {
	Method     string            `json:"method"`               // "PUT" 或 "POST"
	UploadURL  string            `json:"uploadUrl"`
	Headers    map[string]string `json:"headers,omitempty"`    // PUT 模式必带头
	FormFields map[string]string `json:"formFields,omitempty"` // POST (PostObject) 模式表单字段
	ExpiresAt  time.Time         `json:"expiresAt"`
}

type DownloadOpts struct {
	Filename    string
	AsAttach    bool // true 时强制 attachment 下载
	Thumb       bool // true 时尝试附加图片缩略图参数（若后端支持）
	TTL         time.Duration
	ContentType string
}

type ProbeResult struct {
	OK        bool            `json:"ok"`
	Driver    string          `json:"driver"`
	LatencyMs int64           `json:"latencyMs"`
	Checks    map[string]bool `json:"checks"` // write, stat, presign, delete
	Error     string          `json:"error,omitempty"`
	Warnings  []string        `json:"warnings,omitempty"`
}

type BlobStore interface {
	Name() string
	SupportsDirectUpload() bool

	Put(ctx context.Context, key string, r io.Reader, size int64, contentType string) error
	Open(ctx context.Context, key string) (io.ReadCloser, ObjectInfo, error)
	OpenRange(ctx context.Context, key string, offset, length int64) (io.ReadCloser, error)
	Stat(ctx context.Context, key string) (ObjectInfo, error)
	Delete(ctx context.Context, key string) error

	PresignUpload(ctx context.Context, req PresignUploadReq) (*PresignUploadResp, error)
	PresignDownload(ctx context.Context, key string, opts DownloadOpts) (string, error)
}
```

### 3.3 `Registry` 多后端路由与热重载

- 内部使用 `sync.RWMutex` 保护 `drivers map[string]BlobStore`、`active string` 与当前生效配置快照，支持运行期无锁竞争读写。
- **`Reload(cfg StorageSettings) error`**：
  - 始终注册 `local` 驱动。
  - 只要 `aliyun_oss` 或 `s3` 的必填参数齐全，就同时构建并注册对应驱动（即使当前 `active` 不是它），从而保证管理员在控制面板切换后端后，历史附件仍能按 `storage_backend` 命中原驱动。
  - 校验 `cfg.Driver` 对应的驱动必须构建成功，否则返回错误且**不替换**当前线上运行中的 `Registry`。
  - 全部校验通过后原子替换 `drivers` 与 `active`。
- **`Active() BlobStore`**：写入新附件统一使用当前激活后端。
- **`Get(name string) (BlobStore, error)`**：读取、校验、删除已有附件必须按记录的 `att.StorageBackend` 路由。未注册或未配置凭证时返回 `ErrStorageUnavailable`（HTTP `503 STORAGE_UNAVAILABLE`）。
- **`Probe(ctx context.Context, store BlobStore, keyPrefix string) ProbeResult`**：
  - 供控制面板“测试连接”调用，不修改线上 `Registry`。
  - 依次验证：写入小型探针对象 `{keyPrefix}.rushhush-probe/{id}.txt`（`write`） -> `Stat` 校验大小（`stat`） -> 调用 `PresignUpload` 与 `PresignDownload`（`presign`，`local` 后端标记跳过/通过） -> 删除探针对象（`delete`）。
  - 记录总耗时 `latencyMs` 与常见配置告警（如 `s3` 未填 `region`、MinIO 场景可能需开启 `forcePathStyle`、Web 直传需配置 CORS）。

### 3.4 默认内置三大驱动说明

| 驱动名 (`Name()`) | 显示名称 | 实现要点 |
| --- | --- | --- |
| `local` | 本地存储 | 写入 `local.dir`（默认 `data/uploads`）；`SupportsDirectUpload()` 返回 `false`；`OpenRange` 通过 `os.File.Seek` + `io.LimitReader` 实现；读取历史扁平文件名与新分层 Key 时均做 `filepath.Clean` 与目录逃逸校验。 |
| `aliyun_oss` | 阿里云 OSS | 独立一等驱动（`storage_backend = "aliyun_oss"`，与通用 `s3` 区分）。支持填写 `region` 自动推导 `https://oss-{region}.aliyuncs.com`、默认 virtual-hosted style；直传支持 `uploadMode: "put"`（Presigned PUT）与 `"post"`（原生 `PostObject` Policy + `content-length-range`）；支持原生 `x-oss-process` 图片缩放参数（可通过阿里云 OSS Go SDK v2 或 S3 兼容签名 + OSS 专属参数实现）。 |
| `s3` | S3 兼容存储 | 基于 `aws-sdk-go-v2/service/s3`；适配 AWS S3、Cloudflare R2、MinIO、腾讯云 COS、Ceph RGW 等；支持 `forcePathStyle`（MinIO 等自建通常需开启）；`PresignUpload` 使用 `PresignPutObject` 并将 `Content-Type` 与 `Content-Length` 签入请求。 |

### 3.5 对象 Key 命名规范

新增对象统一采用分层 Key：

```text
{prefix}channels/{channelId}/{YYYY}/{MM}/{attachmentId}{ext}
```

- `{prefix}`：来自当前后端的 `key_prefix`（如 `rushhush/`，可为空）。
- `{ext}`：仅允许经过白名单校验且转为小写的安全扩展名（如 `.png`、`.pdf`）。
- **禁止**将用户原始 `filename` 拼入对象 Key 或本地磁盘路径，原始文件名仅存于 SQLite `filename` 字段并用于下载时的 `Content-Disposition`。

---

## 4. `config.yaml` 初始配置、优先级与持久化

### 4.1 YAML 配置结构

```yaml
storage:
  # 当前写入后端：local | aliyun_oss | s3
  driver: local
  # 仅当 driver 支持直传时生效；设为 false 可强制走服务端 proxy
  direct_upload: true
  # 单文件大小上限（MB）。建议默认 25 或 50；如需严格兼容旧行为可设为 10
  max_upload_mb: 25
  # 允许的扩展名白名单（统一小写匹配；禁止 svg 以防 XSS）
  allowed_extensions:
    - png
    - jpg
    - jpeg
    - gif
    - webp
    - txt
    - pdf
    - zip
  # 预签名 URL 有效期（秒）
  presign_upload_ttl_sec: 300
  presign_download_ttl_sec: 300
  # 下载是否要求登录鉴权（推荐 true）
  require_auth_download: true
  # 孤儿附件清理阈值（小时）：pending 未确认或未绑定 message_id
  orphan_cleanup_hours: 24

  # 后端 1：本地磁盘存储
  local:
    dir: data/uploads

  # 后端 2：阿里云 OSS
  aliyun_oss:
    region: "oss-cn-hangzhou"
    endpoint: ""                  # 留空时按 region 自动推导为 https://{region}.aliyuncs.com
    bucket: ""
    access_key_id: ""             # 建议通过环境变量或控制面板加密保存
    access_key_secret: ""
    upload_mode: "put"            # put | post（post 为 OSS 原生 PostObject Policy）
    key_prefix: "rushhush/"
    public_base_url: ""           # 可选 CDN/自定义域名
    image_process_style: "x-oss-process=image/resize,w_480,m_lfit"

  # 后端 3：S3 兼容存储（AWS S3 / R2 / MinIO / 腾讯云 COS 等）
  s3:
    endpoint: ""                  # 例：https://<id>.r2.cloudflarestorage.com / http://127.0.0.1:9000
    region: "auto"                # AWS S3/COS 按实际填写；R2 可填 auto
    bucket: ""
    access_key_id: ""
    secret_access_key: ""
    force_path_style: false       # MinIO 等自建通常设为 true；R2/AWS 通常为 false
    key_prefix: "rushhush/"
    public_base_url: ""
    image_process_style: ""
```

### 4.2 配置来源与优先级（对齐现有 `server_settings.game_lan_json` 模式）

1. **首次启动（种子阶段）**：以 `config.yaml`（叠加环境变量覆盖）作为初始种子写入 SQLite `server_settings.storage_json`。
2. **运行时（默认模式）**：初始化后以 SQLite `server_settings.storage_json` 为唯一运行时配置源。管理员在 `/admin` 控制面板修改保存后，先校验并构建新 `Registry`，成功后持久化到 `server_settings.storage_json` 并原子热生效，**无需重启服务**。
3. **只读锁定模式（GitOps / 不可变部署可选）**：当环境变量 `RUSHHUSH_STORAGE_LOCKED=true` 时，强制以 `config.yaml` + 环境变量为准，忽略数据库修改，控制面板以只读状态展示（禁止保存）。

### 4.3 环境变量覆盖

- `RUSHHUSH_STORAGE_LOCKED`（`true` / `false`，锁定控制面板编辑）
- `RUSHHUSH_STORAGE_DRIVER`（`local` | `aliyun_oss` | `s3`）
- `RUSHHUSH_STORAGE_DIRECT_UPLOAD`
- `RUSHHUSH_STORAGE_ALIYUN_OSS_REGION`
- `RUSHHUSH_STORAGE_ALIYUN_OSS_ENDPOINT`
- `RUSHHUSH_STORAGE_ALIYUN_OSS_BUCKET`
- `RUSHHUSH_STORAGE_ALIYUN_OSS_ACCESS_KEY_ID`
- `RUSHHUSH_STORAGE_ALIYUN_OSS_ACCESS_KEY_SECRET`
- `RUSHHUSH_STORAGE_S3_ENDPOINT`
- `RUSHHUSH_STORAGE_S3_REGION`
- `RUSHHUSH_STORAGE_S3_BUCKET`
- `RUSHHUSH_STORAGE_S3_ACCESS_KEY_ID`
- `RUSHHUSH_STORAGE_S3_SECRET_ACCESS_KEY`
- `RUSHHUSH_STORAGE_S3_FORCE_PATH_STYLE`

### 4.4 凭证静态加密

- 持久化到 SQLite `server_settings.storage_json` 前，服务端使用由 `data_dir/secrets.json` 中的实例密钥（通过 SHA-256 / HKDF 派生 32 字节密钥）对 `aliyunOss.accessKeySecret` 与 `s3.secretAccessKey` 执行 **AES-256-GCM** 加密，存储格式示例：`enc:v1:<base64(nonce|ciphertext)>`。
- 目的：避免通过 `/api/v1/admin/backup` 导出数据库备份或拷贝 `rushhush.db` 时直接明文泄露云端 AK/SK。
- 读取时若值为 `enc:v1:` 前缀则解密到内存；兼容未加密历史明文并在下次保存时自动重加密。

---

## 5. SQLite 增量迁移 (`rushhush-server/internal/store/store.go`)

### 5.1 `server_settings` 表新增列

对齐现有 `ensureColumn` 机制，增加存储运行时配置列：

```sql
ALTER TABLE server_settings ADD COLUMN storage_json TEXT NOT NULL DEFAULT '{}';
```

- 首次启动或存量数据库升级检测到 `storage_json == '{}'` 时，使用 `cfg.Storage`（已叠加环境变量）初始化并加密敏感字段后写入。
- 新增 `store.GetStorageSettings()` 与 `store.UpdateStorageSettings(...)` 方法。

### 5.2 `attachments` 表新增列与索引

保留既有列：`id, channel_id, uploader_id, filename, storage_name, content_type, size, is_image, created_at`。

- `local` 后端下，`storage_name` 兼容既有扁平文件名或新分层相对路径。
- `aliyun_oss` / `s3` 后端下，`storage_name` 存放完整对象 Key。
- 对外响应字段 `url` 继续由逻辑路径 `"/api/v1/attachments/" + att.ID` 动态生成，不持久化云厂商 URL。

启动初始化时通过 `ensureColumn` 按需执行：

```sql
ALTER TABLE attachments ADD COLUMN storage_backend TEXT NOT NULL DEFAULT 'local';
ALTER TABLE attachments ADD COLUMN status TEXT NOT NULL DEFAULT 'ready';
ALTER TABLE attachments ADD COLUMN message_id TEXT NOT NULL DEFAULT '';
ALTER TABLE attachments ADD COLUMN sha256 TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_attachments_status_created
    ON attachments(status, created_at);
CREATE INDEX IF NOT EXISTS idx_attachments_message_id
    ON attachments(message_id);
```

- `storage_backend` 取值：`'local' | 'aliyun_oss' | 's3'`（存量记录默认 `'local'`）。
- `status` 取值：`'pending'`（`presign` 后、`complete` 前）| `'ready'`（存量记录默认 `'ready'`）。
- 提供 `store.StorageStats()` 按 `storage_backend` 汇总 `COUNT(*)` 与 `COALESCE(SUM(size), 0)`，供控制面板展示。

---

## 6. REST API 契约与错误码

### 6.1 申请上传凭证：`POST /api/v1/channels/{channelId}/attachments/presign`

校验当前用户对目标频道的发言/上传权限、扩展名白名单与声明文件大小。

**请求体：**

```json
{
  "filename": "screenshot.png",
  "contentType": "image/png",
  "size": 245812,
  "sha256": "optional-hex-string"
}
```

**响应体（直传模式 `mode: "direct"`）：**

```json
{
  "mode": "direct",
  "attachmentId": "att_01j...",
  "method": "PUT",
  "uploadUrl": "https://bucket.oss-cn-hangzhou.aliyuncs.com/rushhush/channels/ch_1/2026/12/att_01j.png?...",
  "headers": {
    "Content-Type": "image/png",
    "Content-Length": "245812"
  },
  "formFields": {},
  "expiresAt": "2026-12-23T04:10:00Z"
}
```

> 当 `aliyun_oss` 使用 `uploadMode: "post"` 时，`method` 为 `"POST"`，`headers` 可为空，表单字段置于 `formFields`。

**响应体（代理回退模式 `mode: "proxy"`）：**

```json
{
  "mode": "proxy",
  "uploadUrl": "/api/v1/channels/ch_1/attachments"
}
```

### 6.2 确认直传完成：`POST /api/v1/channels/{channelId}/attachments/{attachmentId}/complete`

服务端执行严格校验：

1. 查询记录，确认 `channel_id == channelId`、`uploader_id == currentUser.ID`、`status == 'pending'`。
2. 按 `storage_backend` 获取 `BlobStore`，调用 `Stat(storage_name)`：
   - 对象不存在则返回错误。
   - 若 `info.Size <= 0 || info.Size > maxUploadBytes`，删除对象与记录并返回 `FILE_TOO_LARGE` (413)。
   - 若与 `presign` 声明的 `size` 不一致（针对精确 `PUT`），拒绝并清理。
3. 调用 `OpenRange(storage_name, 0, 512)` 读取文件头部字节，使用 `http.DetectContentType` 检测实际 MIME（Magic Bytes）：
   - 防止将 HTML/EXE/JS 伪造为 `.png`、`.jpg` 或 `.pdf`。
   - 检测失败或不在允许类型范围内时，立即调用 `Delete(storage_name)` 与删除数据库记录，返回 `UNSUPPORTED_MEDIA_TYPE` (400)。
4. 更新数据库记录：`status = 'ready'`、实测 `size`、`content_type`、`is_image`，返回标准 `Attachment` JSON（含 `url: "/api/v1/attachments/{attachmentId}"`）。

### 6.3 兼容代理上传：`POST /api/v1/channels/{channelId}/attachments`

- 保留原有 `multipart/form-data` 接口，供 `local` 模式及 `direct_upload: false` 时使用。
- 内部写入改由 `blobstore.Active().Put(...)` 承担，写入前同样执行扩展名、大小与 Magic Bytes 校验，成功后直接落库 `status = 'ready'`。

### 6.4 发送消息绑定附件：`POST /api/v1/channels/{channelId}/messages`

绑定 `attachmentIds` 时在事务内校验每条附件：

- 存在且 `channel_id == channelId`
- `uploader_id == currentUser.ID`
- `status == 'ready'`（否则返回 `409 ATTACHMENT_NOT_READY`）
- `message_id == ''`（防止跨消息复用他人或历史附件）

校验通过后写入消息并回写 `attachments.message_id = msg.ID`。

### 6.5 下载与缩略图：`GET /api/v1/attachments/{attachmentId}`

支持可选查询参数 `?thumb=1`。

- 若 `require_auth_download` 为 `true`，校验登录态与频道访问权限。
- 仅允许读取 `status == 'ready'` 的附件。
- 按记录的 `storage_backend` 从 `Registry` 获取对应驱动：
  - **`local`**：流式返回内容，强制 `X-Content-Type-Options: nosniff`；非图片强制 `Content-Disposition: attachment; filename*=UTF-8''...`。
  - **`aliyun_oss` / `s3`**：调用 `PresignDownload` 生成短时效 URL：
    - 非图片附加 `response-content-disposition=attachment; filename*=UTF-8''...` 与 `response-content-type`。
    - `?thumb=1` 且为图片、且配置了 `image_process_style` 时附加缩放参数（不支持时回退原图）。
    - 返回 **`302 Found`**、`Location: <presignedUrl>`、`Cache-Control: private, no-store`。

### 6.6 控制面板存储管理接口（Admin Only，`s.requireAdmin`）

#### `GET /api/v1/admin/storage`

返回当前运行时存储配置（三种后端独立保留配置）、可用后端清单、只读锁定状态及各后端附件统计：

```json
{
  "availableDrivers": ["local", "aliyun_oss", "s3"],
  "locked": false,
  "settings": {
    "driver": "local",
    "directUpload": true,
    "maxUploadMb": 25,
    "allowedExtensions": ["png", "jpg", "jpeg", "gif", "webp", "txt", "pdf", "zip"],
    "presignUploadTtlSec": 300,
    "presignDownloadTtlSec": 300,
    "requireAuthDownload": true,
    "orphanCleanupHours": 24,
    "local": {
      "dir": "data/uploads"
    },
    "aliyunOss": {
      "region": "oss-cn-hangzhou",
      "endpoint": "",
      "bucket": "",
      "accessKeyId": "",
      "hasAccessKeySecret": false,
      "accessKeySecretMasked": "",
      "uploadMode": "put",
      "keyPrefix": "rushhush/",
      "publicBaseUrl": "",
      "imageProcessStyle": "x-oss-process=image/resize,w_480,m_lfit"
    },
    "s3": {
      "endpoint": "",
      "region": "auto",
      "bucket": "",
      "accessKeyId": "",
      "hasSecretAccessKey": false,
      "secretAccessKeyMasked": "",
      "forcePathStyle": false,
      "keyPrefix": "rushhush/",
      "publicBaseUrl": "",
      "imageProcessStyle": ""
    }
  },
  "stats": {
    "local": { "count": 42, "bytes": 18294012 },
    "aliyun_oss": { "count": 0, "bytes": 0 },
    "s3": { "count": 0, "bytes": 0 }
  }
}
```

> **脱敏规则**：绝不返回明文 `accessKeySecret` 或 `secretAccessKey`，仅返回 `has*` 布尔值与后四位掩码（如 `"****9f2a"`）。

#### `PATCH /api/v1/admin/storage`

- 仅 `owner` / `admin` 可调用；若 `locked == true`，返回 `403 FORBIDDEN`。
- **配置校验**：切换或保存前校验 `driver` 属于 `["local", "aliyun_oss", "s3"]`，且当前激活 `driver` 的必填字段齐全（例如切到 `aliyun_oss` 需校验 `bucket`、`region/endpoint`、`accessKeyId`、`accessKeySecret`；切到 `s3` 需校验 `bucket`、`endpoint/region`、`accessKeyId`、`secretAccessKey`），失败返回 `400 STORAGE_CONFIG_INVALID`。
- **密钥保留语义**：
  - 请求中 `aliyunOss.accessKeySecret` 或 `s3.secretAccessKey` 为空字符串 `""` 或省略时，**保留数据库已存密文**。
  - 传非空字符串时使用 AES-256-GCM 加密后覆盖。
  - 显式清空需传 `clearAccessKeySecret: true` / `clearSecretAccessKey: true`。
- **原子生效**：先构造新 `Registry` 并校验目标驱动初始化成功，再写入 `server_settings.storage_json` 并原子热替换线上 `Registry`。
- **审计日志**：记录 `storage.updated`（包含 `driver`、`directUpload`、`maxUploadMb` 等非敏感字段，**严禁**将 AK/SK 写入 `audit_logs.meta_json`）。

#### `POST /api/v1/admin/storage/test`

- 接收草稿配置（格式同 `PATCH` 请求，空密钥自动回填已存密钥），可选指定 `targetDriver`（默认取草稿的 `driver`）。
- 调用 `blobstore.Probe(...)` 对临时构建的驱动实例执行连通性测试，不影响线上正在运行的 `Registry`。
- 响应示例：

```json
{
  "ok": true,
  "driver": "aliyun_oss",
  "latencyMs": 148,
  "checks": {
    "write": true,
    "stat": true,
    "presign": true,
    "delete": true
  },
  "error": "",
  "warnings": [
    "Web 客户端直传前请确认 Bucket 已配置允许当前站点的 CORS 规则"
  ]
}
```

#### `POST /api/v1/admin/storage/cleanup`

手动触发一次孤儿附件清理任务（按当前 `orphanCleanupHours` 阈值），返回 `{ "deletedCount": 3, "freedBytes": 421008 }`。

### 6.7 错误码

| 错误码 | HTTP 状态 | 触发场景 |
| --- | --- | --- |
| `STORAGE_CONFIG_INVALID` | 400 | 控制面板提交的存储驱动名非法，或目标后端必填参数缺失 |
| `UNSUPPORTED_MEDIA_TYPE` | 400 | 扩展名不在白名单，或 Magic Bytes 校验不匹配 |
| `ATTACHMENT_NOT_READY` | 409 | 绑定消息或下载时附件仍处于 `pending` 状态 |
| `FILE_TOO_LARGE` | 413 | 声明大小或 `Stat` 实测大小超过 `storage.max_upload_mb` |
| `STORAGE_UNAVAILABLE` | 503 | 目标存储后端未配置、凭证失效或对象存储不可达 |

---

## 7. 客户端与控制面板实现方案

### 7.1 管理控制面板 (`rushhush-web/src/components/AdminConsole.tsx`)

- 在 `AdminTab` 中新增 `'storage'` Tab（显示名称：**「文件与对象存储」**），置于 `'settings'` 与 `'gamelan'` 附近。
- 在 `src/lib/protocol.ts` 中新增 `StorageDriver`（`'local' | 'aliyun_oss' | 's3'`）、`StorageSettings`、`StorageStats`、`AdminStorageResponse`、`StorageProbeResult` 等类型。
- 在 `src/lib/api.ts` 中新增 `adminGetStorage()`、`adminUpdateStorage(draft)`、`adminTestStorage(draft, targetDriver?)`、`adminCleanupStorage()` 方法。
- **页面结构与交互规范**：
  1. **顶部操作栏**：当前生效后端徽标（`本地存储` / `阿里云 OSS` / `S3 兼容`）、各后端历史附件数量与占用空间汇总卡片、`测试连接` 按钮与 `保存并生效` 按钮（`locked == true` 时禁用保存并提示由环境变量锁定）。
  2. **存储后端切换卡片（默认内置 3 项，切换 Tab 保留各后端草稿）**：
     - **`local`（本地存储）**：配置存储目录 `dir`（默认 `data/uploads`），提示该后端固定走服务端中转（`proxy`）。
     - **`aliyun_oss`（阿里云 OSS）**：
       - Region：常用地域预设下拉（华东 1 杭州、华东 2 上海、华北 2 北京、华南 1 深圳、中国香港、新加坡等）+ 自定义输入，自动推导默认 Endpoint `https://{region}.aliyuncs.com`。
       - Endpoint（可选覆盖）、Bucket、AccessKey ID、AccessKey Secret（密码输入框；已配置时 placeholder 显示 `已配置 (****xxxx)，留空保持不变`）。
       - 对象前缀 `keyPrefix`、直传方式（`PUT 预签名` / `POST PostObject`）、缩略图样式 `imageProcessStyle`（默认 `x-oss-process=image/resize,w_480,m_lfit`）、可选 `publicBaseUrl`。
       - 折叠区：「一键复制阿里云 OSS CORS 配置」。
     - **`s3`（S3 兼容存储）**：
       - 快捷预设按钮：**AWS S3** / **Cloudflare R2** / **MinIO** / **腾讯云 COS**（点击填充 Endpoint 占位模板与 `forcePathStyle` 建议值）。
       - Endpoint、Region、Bucket、Access Key ID、Secret Access Key（留空保持不变）、`forcePathStyle` 开关、对象前缀 `keyPrefix`、可选 `publicBaseUrl` 与 `imageProcessStyle`。
       - 折叠区：「一键复制 S3 CORS 配置」。
  3. **通用上传与安全策略卡片**：`directUpload` 开关（当前选择 `local` 时置灰并说明）、`maxUploadMb`、`allowedExtensions` 编辑、`presignUploadTtlSec`、`presignDownloadTtlSec`、`requireAuthDownload` 开关、`orphanCleanupHours` 以及「立即清理孤儿附件」按钮。
  4. **测试结果反馈面板**：清晰展示 `write / stat / presign / delete` 四项状态、耗时（ms）、错误详情及常见排错提示（如 CORS、403 权限、`forcePathStyle`）。

### 7.2 Web 客户端 (`rushhush-web`)

- **`src/lib/api.ts`**：
  - 新增统一入口 `uploadAttachment(channelId, file, onProgress)`：
    1. 调用 `POST .../attachments/presign`。
    2. 若 `mode === 'direct'`：使用 `XMLHttpRequest` 执行 `PUT`（或构建 `FormData` 执行 `POST`），监听 `xhr.upload.onprogress` 上报百分比进度；成功后调用 `POST .../complete`。
    3. 若 `mode === 'proxy'`：复用原 multipart 上传路径，并同样通过 `XMLHttpRequest` 上报进度。
- **`src/components/ClientWorkspace.tsx`**：
  - 增加上传进度条与失败重试提示。
  - 输入框支持 `Ctrl+V` 粘贴剪贴板图片（监听 `onPaste` 读取 `clipboardData.items` 中的 `image/*`）。
  - 消息区支持拖拽文件上传（`onDragOver` / `onDrop` + 遮罩提示）。
  - 消息列表图片渲染使用 `/api/v1/attachments/{id}?thumb=1`，点击灯箱加载原图 URL。

### 7.3 Desktop 客户端 (`rushhush-desktop`, Rust `iced 0.14`)

- **`src-tauri/Cargo.toml`**：
  - `reqwest` 的 `features` 增加 `"multipart"`。
  - `iced` 将 `"image-without-codecs"` 调整为启用 `"image"`（或直接引入 `image` crate 解码图片生成 `iced::widget::image::Handle::from_rgba`）。
  - 引入 `rfd`（系统原生文件选择对话框与另存为对话框）。
  - 可选引入 `arboard`，用于支持 `Ctrl+V` 粘贴剪贴板截图。
- **`src-tauri/src/api_client.rs`**：
  - 新增 `Attachment`、`PresignRequest`、`PresignResponse` 结构体。
  - `ChatMessage` 补齐 `#[serde(default)] pub attachments: Vec<Attachment>` 与 `#[serde(default)] pub pinned: bool`。
  - 新增 `upload_attachment(...)`（完整实现 `presign -> direct PUT/POST 或 proxy multipart -> complete`）。
  - 新增 `download_attachment(...)`（`reqwest` 默认跟随 `302 Found` 跳转下载字节流）。
- **`src-tauri/src/main.rs`**：
  - 输入框旁新增附件/图片选择按钮，触发 `rfd::AsyncFileDialog`。
  - 订阅 `iced::window::Event::FileDropped` 支持拖拽文件到窗口发送。
  - 增加待发附件预览条：展示文件名/缩略图、上传状态/进度与移除按钮。
  - 消息区渲染附件：
    - `is_image == true`：异步拉取图片并写入内存 LRU 缓存（避免滚动重复下载），渲染缩略图；点击打开大图预览遮罩并支持“另存为”。
    - `is_image == false`：渲染文件卡片（图标、文件名、大小），点击触发 `rfd` 另存为。

### 7.4 Mobile 客户端 (`rushhush-mobile`)

复用同一套 `presign -> direct/proxy -> complete` 上传协议与 `GET /api/v1/attachments/{id}`（含 `?thumb=1`）下载逻辑。

---

## 8. 安全与运维检查清单

### 8.1 第三方对象存储 Bucket CORS 模板（Web 直传必需）

```json
[
  {
    "AllowedOrigins": ["https://your-web-domain.example"],
    "AllowedMethods": ["GET", "HEAD", "PUT", "POST"],
    "AllowedHeaders": ["Content-Type", "Content-Length", "Authorization", "x-amz-*", "x-oss-*"],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3600
  }
]
```

> 阿里云 OSS / AWS S3 / R2 / COS 控制台均可导入等价规则；生产环境禁止将 `AllowedOrigins` 长期设为 `*`（本地联调可临时放开）。

### 8.2 控制面板密钥与权限保护

- 数据库 `server_settings.storage_json` 中的 `accessKeySecret` / `secretAccessKey` 必须经 AES-256-GCM 静态加密后落盘（密钥来源于 `data_dir/secrets.json`）。
- `GET /api/v1/admin/storage` 严格脱敏，绝不下发密钥明文；`audit_logs.meta_json` 严禁写入 AK/SK。
- 生产不可变部署可启用 `RUSHHUSH_STORAGE_LOCKED=true`，将存储配置锁定为 `config.yaml` / 环境变量只读。
- Bucket 设为**私有读写**，关闭公共列表与公共写；为服务端创建独立 IAM / RAM 子账号，仅授予 `key_prefix` 前缀下的 `PutObject`、`GetObject`、`HeadObject`、`DeleteObject`。
- **绝不**向普通客户端下发永久 AK/SK 或全 Bucket 管理权限。

### 8.3 内容安全

- `PresignUpload` 必须签入 `Content-Type` 与 `Content-Length`（OSS `PostObject` 必须在 Policy 中声明 `content-length-range`）。
- `complete` 阶段必须执行 `Stat` + `OpenRange(0, 512)` Magic Bytes 双重校验。
- 非图片下载强制 `Content-Disposition: attachment` + `X-Content-Type-Options: nosniff`；默认禁止 `.svg` 内联渲染以防存储型 XSS。

### 8.4 孤儿文件清理

- 服务端后台定时任务（默认每小时执行一次，阈值 `storage.orphan_cleanup_hours` 默认 24h）扫描：
  - `status = 'pending'` 且超过阈值仍未 `complete` 的记录。
  - `status = 'ready'` 且 `message_id = ''` 超过阈值仍未绑定消息的记录。
- 按每条记录的 `storage_backend` 调用对应 `Delete(storage_name)`，成功后删除数据库行。
- 对象存储侧建议额外配置 Lifecycle 规则（如 `pending` 前缀或未完成分片自动过期）作为兜底。

### 8.5 限流与配额

- 对 `POST .../attachments/presign` 与 `POST .../attachments` 施加单用户/IP 频次限制（如 `20 次/分钟`）。
- 建议按用户统计单日累计上传字节数配额，防止恶意刷满对象存储容量与流出带宽。

---

## 9. 主会话分阶段实施顺序与验收清单

### 实施顺序

| 阶段 | 范围 | 主要任务 |
| --- | --- | --- |
| **Phase A** | Server (`rushhush-server`) | 实现 `internal/blobstore/`（接口、`crypto.go`、`Registry.Reload`/`Probe`、`local`、`aliyun_oss`、`s3`）；`config.go` 增加 `StorageConfig` 与环境变量覆盖；SQLite 增量迁移 `server_settings.storage_json` 与 `attachments` 新列；实现 `/api/v1/admin/storage*` 管理接口（脱敏、密钥保留、测试连接、热切换、手动清理）；实现 `presign` / `complete`、改造 `attachments` 与 `messages` 绑定校验及 `GET /api/v1/attachments/{id}` `302` 路由；新增孤儿清理后台任务与单元测试。 |
| **Phase B** | Web & Admin (`rushhush-web`) | `protocol.ts` / `api.ts` 增加管理端存储类型与方法；`AdminConsole.tsx` 新增「文件与对象存储」Tab（内置 `local` / `aliyun_oss` / `s3` 三后端表单、快捷预设、CORS 模板复制、测试连接与热切换）；`api.ts` 接入 `presign` 统一分流与 XHR 上传进度；`ClientWorkspace.tsx` 补齐进度条、`Ctrl+V` 粘贴截图、拖拽上传与 `?thumb=1` 缩略图。 |
| **Phase C** | Desktop (`rushhush-desktop`) | 更新 `Cargo.toml` 依赖；`api_client.rs` 补齐附件模型与上传/下载方法；`main.rs` 完成选文件、拖拽、待发预览条、缩略图缓存、大图预览遮罩与另存为。 |
| **Phase D** | Docs (`rushhush-docs`) | 在 A/B/C 验收通过后，将新增接口与错误码同步更新至 `specs/openapi.yaml`、`specs/error-codes.md`、`ui-spec.md`。 |

### 验收清单

- [ ] **`local` 默认模式回归**：不配置任何云存储时，默认选中 `local`，`presign` 返回 `mode: "proxy"`，原有上传/下载/发消息全链路正常。
- [ ] **控制面板三后端配置与脱敏**：`/admin`「文件与对象存储」Tab 可独立编辑 `local`、`aliyun_oss`、`s3` 三套配置并保留草稿；保存后刷新页面不返回明文 Secret，留空保存不会覆盖已有 Secret；`RUSHHUSH_STORAGE_LOCKED=true` 时界面只读且 `PATCH` 返回 `403`。
- [ ] **数据库加密与审计脱敏**：检查 SQLite `server_settings.storage_json` 中密钥以 `enc:v1:` 密文存储；`audit_logs` 中无 AK/SK 明文。
- [ ] **测试连接**：点击「测试连接」可准确返回 `write / stat / presign / delete` 四项结果与耗时，且不影响当前线上运行中的 `Registry`。
- [ ] **热切换与多后端共存**：在控制面板从 `local` 热切换至 `aliyun_oss` 或 `s3`（不重启服务），新上传附件走直传且 `GET /api/v1/attachments/{id}` 返回 `302 Found` + `Cache-Control: private, no-store`；切换前上传的历史 `local` 附件仍可正常下载。
- [ ] **伪造文件拦截**：将非图片内容改名为 `.png` 上传，验证 `complete` 阶段被 Magic Bytes 校验拒绝并返回 `400 UNSUPPORTED_MEDIA_TYPE`，且对象与记录均被清理。
- [ ] **未确认附件拦截**：未调用 `complete` 直接调用 `POST .../messages` 绑定 `pending` 附件 ID，验证返回 `409 ATTACHMENT_NOT_READY`。
- [ ] **Web 增强验证**：上传大文件可见进度条；`Ctrl+V` 粘贴截图与拖拽文件可发送；列表加载 `?thumb=1`，灯箱加载原图。
- [ ] **Desktop/Web 互通**：Desktop 与 Web 可互发图片与普通文件，Desktop 可渲染缩略图、打开大图预览并完成文件另存为。
