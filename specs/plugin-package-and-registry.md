# RushHush 插件包、插件库索引与 Ed25519 签名验证规范（V2 · Phase 2A 冻结契约）

> **状态：`Draft → Frozen for Phase 2A`** — 本文档是 [`plugin-v2-server-desktop.md`](./plugin-v2-server-desktop.md) §5 的可执行细化，定义 `.rhplugin` 分发包、`manifest.json`（`apiVersion: 2`）、`hashes.json`、`signature.json`、插件库 `index.json` 及 `Ed25519` 签名验证流程。`rushhush-server`（`wazero` 宿主 / 插件库同步）、`rushhush-desktop`（包管理器 / `wasmtime` / `wry`）与官方插件库 `rushhush-plugins` **必须**按本文实现；机器可读契约为 [`specs/schemas/`](./schemas/) 下的 JSON Schema（draft 2020-12），样例与测试向量位于 [`specs/fixtures/plugin-v2/`](./fixtures/plugin-v2/)，由 `python scripts/validate_plugin_specs.py` 校验（CI 强制）。
>
> 关键词 **必须 / 禁止 / 应当 / 可以** 分别对应 RFC 2119 的 MUST / MUST NOT / SHOULD / MAY。

| 契约 | Schema | 说明 |
| :--- | :--- | :--- |
| `manifest.json` (V2) | [`plugin-manifest-v2.schema.json`](./schemas/plugin-manifest-v2.schema.json) | 插件元数据、`kind` 条件约束、权限、能力、降级 |
| `manifest.json` (V1 遗留) | [`plugin-manifest-v1.schema.json`](./schemas/plugin-manifest-v1.schema.json) | 冻结 V1 `sidecar` 清单形状（宽松，未知字段允许） |
| `hashes.json` | [`plugin-hashes.schema.json`](./schemas/plugin-hashes.schema.json) | 包内逐文件 SHA-256 与大小 |
| `signature.json` | [`plugin-signature.schema.json`](./schemas/plugin-signature.schema.json) | 分离式 Ed25519 签名 |
| `index.json` | [`plugin-registry-index.schema.json`](./schemas/plugin-registry-index.schema.json) | 插件库索引 |

---

## 1. 设计原则

1. **签名覆盖完整语义**：Ed25519 签名同时覆盖 `manifest`、`hashes`、`keyId`、`signedAt`；`hashes` 覆盖包内其余全部文件 → 任何字节级篡改都会被检出。
2. **先验签、后哈希、再解包**：不可信数据在通过验签与摘要校验前不得落盘到插件目录，也不得被执行。
3. **跨语言可复现**：规范化序列化采用 RFC 8785（JCS）的**整数子集**，Go（`encoding/json` + 自实现排序）、Rust（`serde_json` + 自实现 / `serde_jcs`）与 Python 可得到相同字节。
4. **默认拒绝**：未签名、验签失败、公钥未受信或已吊销的包一律拒绝；仅「开发者模式」放宽 *未签名* 与 *未受信公钥*（仍禁止 *签名无效 / 摘要不符 / 公钥已吊销*）。
5. **V1 100% 向后兼容**：`apiVersion: 1` 目录式 `sidecar` 清单无需任何改动（§5）。

---

## 2. `.rhplugin` 包格式

### 2.1 归档布局

`.rhplugin` 是标准 ZIP（PKWARE APPNOTE，无加密，无分卷）。**必须**包含以下三个根级文件，其余为插件载荷：

```text
my-plugin-0.1.0.rhplugin
├── manifest.json     # 必需 · 元数据（§3）
├── hashes.json       # 必需 · 载荷摘要（§3.4）
├── signature.json    # 发布包必需；仅开发者模式允许缺失（§4）
├── plugin.wasm       # kind=wasm 的 entrypoint
├── ui/index.html     # kind=web-extension 的 ui.entry
├── ui/assets/…       # 其他静态资源
└── bin/…             # kind=sidecar 的各平台可执行文件（entrypoints 指向）
```

推荐文件名 `<id>-<version>.rhplugin`（仅为约定，宿主**不得**依赖文件名判定身份，身份以签名后的 `manifest.json` 为准）。

### 2.2 归档条目规则（安全解包）

宿主在读取任何条目内容之前**必须**先检查中央目录，违反任一条即以对应错误码拒绝，且**不得**写入磁盘：

| 规则 | 错误码 |
| :--- | :--- |
| 条目名 UTF-8；使用 `/` 分隔；相对路径；长度 `1..=240` 字符 | `PLUGIN_PACKAGE_UNSAFE_PATH` |
| 禁止以 `/` 开头、含 `\`、盘符前缀（`C:`）、`.` / `..` 段、空段（`//`）、控制字符 | `PLUGIN_PACKAGE_UNSAFE_PATH` |
| 禁止符号链接条目（`external_attr` 高 16 位 `S_IFLNK`） | `PLUGIN_PACKAGE_UNSAFE_PATH` |
| 禁止重复条目，且条目名按 Unicode `casefold` 后不得冲突（避免大小写不敏感文件系统覆盖） | `PLUGIN_PACKAGE_UNSAFE_PATH` |
| 仅允许压缩方法 `Stored(0)` 与 `Deflate(8)`；禁止加密条目 | `PLUGIN_PACKAGE_INVALID` |
| 不是合法 ZIP / 缺少 `manifest.json` 或 `hashes.json` | `PLUGIN_PACKAGE_INVALID` |

目录条目（以 `/` 结尾）允许但被忽略（不参与 `hashes.json`）。解包目标路径**必须**在规范化后仍位于插件目标目录内（二次防御 Zip Slip）。

### 2.3 体积上限（防 Zip Bomb）

| 限制 | 值 | 超限错误码 |
| :--- | :--- | :--- |
| `.rhplugin` 文件总大小 | `<= 128 MiB`（`134217728`） | `PLUGIN_PACKAGE_TOO_LARGE` |
| 条目数（不含目录） | `<= 4096` | `PLUGIN_PACKAGE_TOO_LARGE` |
| 单文件解压后大小 / 全部解压后总大小 | `<= 256 MiB`（`268435456`） | `PLUGIN_PACKAGE_TOO_LARGE` |
| 单条目压缩比（解压 ≥ 1 MiB 时） | `<= 100 : 1` | `PLUGIN_PACKAGE_TOO_LARGE` |
| `manifest.json` / `hashes.json` / `signature.json` 各自 | `<= 1 MiB` | 对应 `*_INVALID` |

读取时**必须**流式限长：实际读到的字节数超过中央目录或 `hashes.json` 声明的 `size` 时立即中止。

### 2.4 JSON 文件解析要求

三个 JSON 元数据文件**必须**是无 BOM 的 UTF-8；解析器**必须**拒绝：重复键、`NaN` / `Infinity`、非法 UTF-8、孤立代理项（lone surrogate），以及**任何浮点数字面量**（含 `2.0`、`1e2`；解析阶段即拒绝，返回对应文件的 `*_INVALID` 错误码）；整数**必须**位于 `[-(2^53-1), 2^53-1]`（I-JSON）。

---

## 3. 元数据文件

### 3.1 `manifest.json`（`apiVersion: 2`）字段

完整约束见 [`plugin-manifest-v2.schema.json`](./schemas/plugin-manifest-v2.schema.json)。顶层未知字段**禁止**（`additionalProperties: false`），厂商扩展使用 `x-<name>` 前缀（宿主忽略）。

| 字段 | 必需 | 说明 |
| :--- | :---: | :--- |
| `id` | ✅ | `^(?!.*\.\.)[a-z0-9][a-z0-9._-]{0,63}$`；V1 `sanitize_plugin_id` 规则的**严格子集**（V2 要求小写，避免大小写不敏感文件系统冲突） |
| `name` / `version` | ✅ | `version` 为 SemVer 2.0（`MAJOR.MINOR.PATCH[-pre][+build]`）；比较时忽略 `+build` |
| `apiVersion` | ✅ | 固定 `2` |
| `kind` | ✅ | `wasm` \| `web-extension` \| `sidecar`；`audio-dsp` 为 V2.5 保留，Phase 2A 宿主**必须**拒绝 |
| `platforms` | ✅ | 非空唯一数组，元素 `server` \| `desktop` \| `web` \| `mobile`；`web`/`mobile` 为前向兼容保留值，Phase 2A 宿主视为不支持 |
| `description` `author{name,url}` `license` `homepage` | | 展示信息；`license` 为 SPDX 表达式；URL **必须** `https://` |
| `minDesktopVersion` / `minServerVersion` | | 宿主版本低于该值 → `PLUGIN_VERSION_INCOMPATIBLE` |
| `entrypoint` | `wasm` 必需 | 包内 `.wasm` 路径 |
| `entrypoints` | `sidecar` 必需 | `<os>-<arch>` → 可执行文件路径；键 `^(windows\|linux\|macos)-(x86_64\|aarch64)$` |
| `ui` | `web-extension` 必需 | `{ mode: none\|declarative\|canvas\|webview, entry?, slots[] }`；`mode=webview` ⇔ 必须有 `entry`，其余模式**禁止** `entry`；缺省等价 `{"mode":"none"}` |
| `permissions` | | 唯一数组，取自白名单 `voice.state` `channel.read` `message.read` `message.send` `storage.kv` `ui.slots` `net.http` `ipc.control` `net.local_loopback`（白名单外 → `PLUGIN_MANIFEST_INVALID`） |
| `capabilities` | | 插件激活期间向服务端上报的动态能力（`^[a-z][a-z0-9]*(\.[a-z0-9_]+)+$`，如 `mesh.easytier`） |
| `fallback` | | `{ missingBehavior: degrade\|disable\|block, degradeTo?: "sfu" }`；`degrade` ⇒ 必须带 `degradeTo`，其余**禁止** |
| `limits` | `wasm` 可选 | `maxMemoryMiB (1..512)`、`maxFuelPerCall`；仅为请求值，宿主按自身上限截断 |
| `autoStart` | | 默认 `false`（V1 兼容字段） |

`ui.slots` 枚举：`SettingsPluginPanel` `VoiceDockAction` `OverlayBadge` `WorkspaceCustomTab` `ChannelContextMenu` `MemberContextMenu` `OverlayRow` `StandaloneWindow`（V1 规范 §4.1 的全部槽位 + `StandaloneWindow`）。

### 3.2 `kind` 条件约束矩阵

| `kind` | 必需 | 禁止 | `platforms` 允许值 | `ui.mode` 允许值 |
| :--- | :--- | :--- | :--- | :--- |
| `wasm` | `entrypoint` | `entrypoints` | `server` `desktop`（含保留值） | `none` `declarative` `canvas` |
| `web-extension` | `ui`（`mode=webview` + `entry`） | `entrypoint` `entrypoints` `limits` | **仅** `desktop`（Server 仅托管静态资源并通过 `roomPlugins` 声明，不执行） | `webview` |
| `sidecar` | `entrypoints` | `entrypoint` `limits` | `server` `desktop` | `none` `declarative` `canvas` |

> **服务端额外限制**：`platforms` 含 `server` 的插件在 `rushhush-server` 内运行时，`ui.mode` 仅 `none` / `declarative` 生效；`sidecar` 经 `Supervisor` 托管，**禁止**服务端静默下发 `sidecar`（沿用 `plugin-v2-server-desktop.md` §4.1）。

### 3.3 路径字段统一规则

`entrypoint` / `entrypoints.*` / `ui.entry` 与 `hashes.json` 的键均遵循 §2.2 路径规则（正则见 Schema `$defs.packagePath`），并且**必须**指向 `hashes.json` 中已登记的文件，否则 `PLUGIN_MANIFEST_INVALID`。

### 3.4 `hashes.json`

```json
{
  "schemaVersion": 1,
  "algorithm": "sha256",
  "files": {
    "manifest.json": { "sha256": "7ace77a4…7e06", "size": 719 },
    "plugin.wasm":   { "sha256": "93a44bbb…9476", "size": 8 }
  }
}
```

- `files` 键集合**必须**与归档中「除 `hashes.json`、`signature.json` 与目录条目之外的全部条目」**完全相等**（`manifest.json` **必须**登记；多出或缺失均为 `PLUGIN_FILE_SET_MISMATCH`）。
- `sha256` 为小写十六进制 64 位；`size` 为字节数（`0..=268435456`）。
- 键顺序不敏感（签名前会规范化）。生成工具**应当**按键字典序输出以便 diff。
- `manifest.json` 的摘要覆盖其**原始字节**；签名覆盖其**解析后的规范化 JSON**（§4.3）。二者互补：前者防止包内残留与签名不一致的多余空白/注释差异，后者提供语义签名。

---

## 4. Ed25519 签名与验签

### 4.1 `signature.json`

```json
{
  "schemaVersion": 1,
  "algorithm": "ed25519",
  "keyId": "sha256:b8fb78af3ff9f41a5e9cf6c4ade3f2ea4bb5ec7e1d8df3cd59571c6781a13227",
  "publicKey": "qB2YlhBo9XWWCqgIEwtG6uYdi8IYpquwwC8nh+i/lH0=",
  "signedAt": "2026-12-23T12:00:00Z",
  "signature": "i7uSRaKp74IVPjrixt1AgbWstmTU3PDGF3YcYZnZDPapxEWncPzxYi9xPet+YIPNnanNVFCWWgDkGMn5NijFDQ=="
}
```

| 字段 | 规则 |
| :--- | :--- |
| `algorithm` | 固定 `ed25519`（RFC 8032 **纯 Ed25519**，非 Ed25519ph / Ed25519ctx） |
| `publicKey` | 32 字节原始公钥的**标准 Base64（带 `=` 填充）**，共 44 字符 |
| `keyId` | `"sha256:" + hex_lower(SHA-256(32 字节原始公钥))`；**必须**与 `publicKey` 一致，否则 `PLUGIN_SIGNATURE_INVALID` |
| `signedAt` | UTC `YYYY-MM-DDTHH:MM:SSZ`（无小数秒、无时区偏移）；仅用于审计展示，**不**用于过期判断 |
| `signature` | 64 字节签名的标准 Base64（带填充），共 88 字符 |

### 4.2 密钥管理

- **信任根**：官方插件库的 Ed25519 公钥**内置于**客户端与服务端发行包（`keyId` 在官网仓库 `rushhush.github.io` 的 `public/plugins/keys/official.json` 与发行说明中公布）；自定义源公钥来自服务端 `plugins.trusted_public_keys` / `pluginTrustedKeys` 下发，**客户端首次使用前必须弹窗经用户确认**，之后持久化到本地受信列表。
- `index.json.signingKeys` **仅供展示与轮换提示**：其中 `status: "active"` 的公钥**禁止**被自动加入受信列表；`status: "revoked"` 的 `keyId` **必须**被采纳（吊销只能降低信任）。
- 吊销优先级最高：`keyId` 命中吊销集合（内置官方吊销列表 ∪ 当前插件库 `signingKeys[revoked]` ∪ 用户手动移除）→ `PLUGIN_SIGNATURE_KEY_REVOKED`，**开发者模式也不放行**。
- 密钥轮换：新旧公钥可同时受信；旧密钥停用后在 `signingKeys` 标记 `revoked`。私钥**必须**离线或存放于 CI Secret（仅发布流水线可读），**禁止**入库。
- 测试密钥：`specs/fixtures/plugin-v2/test-key.json` 仅用于规范测试向量；发行构建**必须**确认其 `keyId` 未被内置信任（CI 应加一条断言）。

### 4.3 规范化 JSON（Canonical JSON）

签名输入使用 **RFC 8785 JSON Canonicalization Scheme（JCS）的整数子集**：

1. 无任何空白；输出 UTF-8，不加 BOM。
2. 对象成员按**键的 UTF-16 码元序**升序排序（不是 UTF-8 字节序，也不是 Unicode 码点序；辅助平面字符如 `😀`(`D83D DE00`) 排在 `U+FB01`(`ﬁ`) **之前**）。
3. 数组保持原顺序。
4. 字符串转义仅限：`\"` `\\` `\b` `\f` `\n` `\r` `\t`，其余 `U+0000..U+001F` 写成小写 `\u00xx`；`/`、`U+007F` 与所有非 ASCII 字符**原样输出**，不得写成 `\uXXXX`。
5. 数字仅允许整数（十进制，无前导零、无 `+`、无 `-0`、无指数）；浮点数字面量已在 §2.4 严格解析阶段被拒绝，规范化器不会遇到。
6. `true` / `false` / `null` 小写。
7. 输入已通过严格解析（§2.4：无重复键）。

### 4.4 签名输入

```text
signingDocument = {
  "hashes":   <hashes.json 解析后的完整对象>,
  "keyId":    <signature.json.keyId>,
  "manifest": <manifest.json 解析后的完整对象>,
  "signedAt": <signature.json.signedAt>
}

message   = ASCII("RushHush-Plugin-Signature-v1\n") || JCS(signingDocument)
signature = Ed25519.Sign(privateKey, message)
```

- 前缀 `RushHush-Plugin-Signature-v1\n` 为**域分隔符**，防止签名被跨协议复用。
- 绑定 `keyId` 与 `signedAt` 防止同一签名被替换元数据后重放。
- `manifest` 以**解析后对象**（而非原始字节）进入 JCS，因此 `manifest.json` 的缩进/键顺序不影响验签；但原始字节仍须与 `hashes.files["manifest.json"]` 吻合（§3.4）。
- `apiVersion: 1` 清单在 `.rhplugin` 内同样以其**原始（未归一化）对象**签名。

**参考测试向量**（`specs/fixtures/plugin-v2/signed-package/`）：`signing-input.json` 为 `JCS(signingDocument)` 的逐字节期望值；`message = 前缀 ‖ signing-input.json 去掉末尾换行`；测试私钥种子 `seedHex`（见 `test-key.json`，**仅测试用**）。任意实现应能：①复现 `signing-input.json`；②用 `publicKey` 验证 `signature.json.signature`；③在篡改任一输入字节后验证失败。

### 4.5 验证流程（规范性顺序）

宿主（Desktop 包管理器 / Server 插件库同步）**必须**按下列顺序执行，首个失败即终止并返回对应错误码。`dev` 表示「开发者模式」。

| # | 步骤 | 失败错误码 |
| :-: | :--- | :--- |
| 1 | 若来自插件库：下载体字节数 / SHA-256 与 `index.json` 条目的 `size` / `sha256` 比对（**先于任何解析**） | `PLUGIN_HASH_MISMATCH` |
| 2 | 文件大小上限（§2.3）；中央目录安全检查（§2.2） | `PLUGIN_PACKAGE_TOO_LARGE` / `PLUGIN_PACKAGE_UNSAFE_PATH` / `PLUGIN_PACKAGE_INVALID` |
| 3 | 严格解析 `manifest.json`；`apiVersion ∉ {1,2}` | `PLUGIN_API_VERSION_UNSUPPORTED` |
| 4 | 按 `apiVersion` 选择 Schema 校验 `manifest.json`（V1 → 归一化，§5） | `PLUGIN_MANIFEST_INVALID` |
| 5 | 严格解析并按 Schema 校验 `hashes.json` | `PLUGIN_HASHES_INVALID` |
| 6 | `signature.json` 缺失：非 `dev` → 拒绝；`dev` → 标记 `signatureStatus = unsigned` 并跳至 #11 | `PLUGIN_SIGNATURE_MISSING` |
| 7 | 严格解析并按 Schema 校验 `signature.json`；Base64 解码长度 `32/64`；`keyId == "sha256:"+SHA256(publicKey)` | `PLUGIN_SIGNATURE_INVALID` |
| 8 | `keyId` 命中吊销集合（**含 `dev`**） | `PLUGIN_SIGNATURE_KEY_REVOKED` |
| 9 | `keyId` 不在受信列表（且 `publicKey` 与受信记录字节一致）：非 `dev` → 拒绝（客户端对「服务端下发的自定义公钥」可在此处弹出信任确认后重试）；`dev` → `signatureStatus = untrusted` | `PLUGIN_SIGNATURE_UNTRUSTED_KEY`（用户拒绝时 `PLUGIN_TRUST_DENIED`） |
| 10 | 构造 `message`（§4.4），**严格** Ed25519 验签：拒绝 `S >= L`（可延展签名）、非规范点编码；Rust 用 `ed25519-dalek` 的 `verify_strict`，Go 用 `crypto/ed25519.Verify` | `PLUGIN_SIGNATURE_INVALID` |
| 11 | 归档条目集合（排除 `hashes.json`、`signature.json`、目录）与 `hashes.files` 键集合相等 | `PLUGIN_FILE_SET_MISMATCH` |
| 12 | 流式计算每个文件 SHA-256 与长度，与 `hashes.files` 比对 | `PLUGIN_HASH_MISMATCH` |
| 13 | 语义检查：宿主 ∈ `platforms`（且非保留值）；`min*Version`；`kind` 对应入口文件存在于 `hashes.files`；`sidecar` 当前 `<os>-<arch>` 有入口 | `PLUGIN_PLATFORM_UNSUPPORTED` / `PLUGIN_VERSION_INCOMPATIBLE` / `PLUGIN_MANIFEST_INVALID` |
| 14 | 若来自插件库：条目 `id` `version` `apiVersion` `kind` `platforms`（集合）`permissions`（若给出，集合）`keyId` 与已验证的清单/签名一致 | `PLUGIN_INDEX_MISMATCH` |
| 15 | 通过后才原子解包到 `…/plugins/<id>/<version>/.tmp-<rand>` 再 `rename`；失败则整目录删除 | — |

**加载期复验**：`sidecar` 可执行文件**必须**在每次启动前重新计算 SHA-256 并与安装目录内 `hashes.json` 比对（沿用 V1 二进制完整性策略）；`wasm` / `web-extension` 载荷**应当**在加载时复验。

**`signatureStatus` 取值**（供 UI 徽标使用）：`verified`（受信公钥验签通过）、`untrusted`（仅 `dev`：公钥未受信但签名有效）、`unsigned`（仅 `dev`：无签名）。`untrusted` / `unsigned` 插件卡片**必须**持续显示醒目风险徽标。

### 4.6 签名生成（发布侧）

1. 构建载荷，计算 `hashes.json`（不含自身与 `signature.json`）。
2. 构造 `signingDocument` 与 `message`（§4.4），用离线私钥签名，写出 `signature.json`。
3. ZIP 打包：条目按名称排序、固定修改时间（建议 `1980-01-01 00:00:00`）、固定 `create_system = 3`（Unix；否则 Python `zipfile` 在 Windows 与 Linux 上产出的字节不同）、固定 `external_attr`（普通文件 `0o100644 << 16`）、使用 `Stored` 压缩，以获得**可复现构建**（索引中的整包 `sha256` 依赖字节一致）。
4. 自检：用 §4.5 参考验证器对生成的 `.rhplugin` 回读验证。

---

## 5. V1 → V2 兼容映射

V1 清单（`apiVersion: 1`，见 [`plugin-architecture.md`](./plugin-architecture.md) §3.1）**无需改写**，由 [`plugin-manifest-v1.schema.json`](./schemas/plugin-manifest-v1.schema.json) 校验（宽松：未知字段忽略、`id` 保持 `[a-zA-Z0-9._-]{1,64}`、`version` 为任意非空字符串）。宿主在内存中归一化为 V2 视图：

| V1 字段 | V2 归一化视图 |
| :--- | :--- |
| `apiVersion: 1` | `apiVersion: 2`（内部）；IPC `Hello` 帧仍回传插件自身声明的 `apiVersion`，V1 IPC 协议**不变** |
| `kind`（缺省或 `"sidecar"`；其他值 → `PLUGIN_MANIFEST_INVALID`） | `kind: "sidecar"` |
| （无 `platforms`） | `platforms: ["desktop"]` |
| `entrypoints` | `entrypoints`（原样） |
| `sha256`（`<target>` → 十六进制，不区分大小写） | `x-legacy-sha256`；**仍然有效**：启动前对该目标二进制校验，不匹配拒绝启动；字段省略时允许本地开发二进制并记 `sha256_verified = false` |
| `capabilities` / `permissions` / `autoStart` | 原样 |
| `uiSlots`（非空） / 空 | `ui: { mode: "declarative", slots: uiSlots }` / `ui: { mode: "none" }` |
| （无 `fallback`） | 无降级声明（沿用 V1 `Builtin Fallback` 机制） |

约束：

1. **目录式 V1 插件**（`UserDir` / `BundledDir` / `BuiltinFallback`，含 `rushhush.easytier`）**不属于** `.rhplugin` 分发路径，沿用 V1 信任模型（本地已安装即信任，二进制 `sha256` 可选），**不要求** `hashes.json` / `signature.json`，也**不受**开发者模式开关影响。V1 的目录优先级、`sanitize_plugin_id`、IPC 管道与 9B 分帧完全不变。
2. **`.rhplugin` 内承载 V1 清单**允许（便于官方库分发既有 `sidecar`），此时 §4.5 全部步骤照常执行（签名必需），`manifest` 以原始 V1 对象进入签名文档；`index.json` 条目 `apiVersion` 填 `1`。新发布**应当**使用 V2。
3. 归一化结果**必须**能通过 V2 Schema（`id` 为小写、`version` 为 SemVer 时）；若 V1 的 `id` 含大写或 `version` 非 SemVer，宿主仅作为遗留目录插件加载，**不得**进入 `.rhplugin` 安装/升级链路。
4. 同一 `id` 同时存在目录式 V1 与已安装 V2 包时，按 V1 目录优先级（`UserDir` > `BundledDir` > `BuiltinFallback`，V2 包安装目录视为 `UserDir`）解析，后装者覆盖。

---

## 6. 插件库 `index.json`

### 6.1 字段

完整约束见 [`plugin-registry-index.schema.json`](./schemas/plugin-registry-index.schema.json)。顶层未知字段**禁止**；条目未知字段**禁止**（扩展需提升 `schemaVersion`）。

| 顶层字段 | 必需 | 说明 |
| :--- | :---: | :--- |
| `schemaVersion` | ✅ | 固定 `1`；宿主遇到其他值 → `PLUGIN_REGISTRY_SCHEMA_UNSUPPORTED` |
| `registryName` | ✅ | 展示名（`1..=80`） |
| `updatedAt` | ✅ | UTC `YYYY-MM-DDTHH:MM:SSZ`；每次发布**必须**单调不减 |
| `homepage` | | 插件库主页 |
| `signingKeys[]` | | `{ keyId, publicKey, name?, status: active\|revoked, revokedAt? }`（信任语义见 §4.2） |
| `plugins[]` | ✅ | 发布条目数组（`<= 4096`） |

| `plugins[]` 条目字段 | 必需 | 说明 |
| :--- | :---: | :--- |
| `id` `name` `version` `apiVersion` `kind` `platforms` | ✅ | 与包内清单一致（`apiVersion` ∈ `{1,2}`）；`platforms` 含保留值时视为该端不支持 |
| `downloadUrl` | ✅ | 绝对 `http(s)` URL，或**相对 `index.json` URL 解析**的相对引用；其他 scheme（`file:` `javascript:` `data:` 协议相对 `//host`）一律拒绝 |
| `sha256` | ✅ | **整个 `.rhplugin` 文件**的小写十六进制 SHA-256 |
| `size` | ✅ | 文件字节数（`1..=134217728`） |
| `keyId` | ✅ | 包签名公钥指纹，用于安装前预判是否受信 |
| `targets` | `sidecar` 必需 | 包内含有的 `<os>-<arch>` 列表，客户端据此在下载前跳过不兼容平台 |
| `minDesktopVersion` `minServerVersion` | | 与清单一致，用于安装前过滤（以清单为准） |
| `summary` `description` `author` `license` `homepage` `permissions` `publishedAt` | | 展示字段；`permissions` 仅用于安装前展示，与签名清单不一致 → `PLUGIN_INDEX_MISMATCH` |
| `yanked` | | `true` 时不再作为新安装/升级候选，已安装者保留并提示 |

### 6.2 语义规则（Schema 之外，客户端/服务端/发布 CI 均须检查）

1. `(id, version)` 在 `plugins[]` 内**唯一**；违反 → `PLUGIN_REGISTRY_INDEX_INVALID`。
2. `kind=web-extension` ⇒ `platforms == ["desktop"]`；`kind=sidecar` ⇒ 必须有 `targets`；其他 `kind` **禁止**出现 `targets`。
3. 同一 `id` 的多个版本：客户端选择「满足宿主平台与 `min*Version`、未 `yanked`、SemVer 最高」的条目；**禁止**自动降级到更低版本。
4. 索引**不是**信任边界：任何条目字段都必须在下载后与已验签清单交叉校验（§4.5 #14）。
5. `.rhplugin` 下载的 HTTP 重定向最多 3 次且**不得**从 `https` 降级到 `http`。

### 6.3 插件库 URL 规则与缓存

- 解析优先级、`https://` 强制、`http://` 仅限 `localhost` / 私有 IP / 开发者模式、按源隔离缓存、非官方公钥确认框：沿用 [`plugin-v2-server-desktop.md`](./plugin-v2-server-desktop.md) §5.1；非法 URL → `PLUGIN_REGISTRY_URL_INVALID`。
- 拉取 `index.json`：超时 `10s`，体积上限 `8 MiB`；网络/HTTP 错误 → `PLUGIN_REGISTRY_UNAVAILABLE`（沿用上次成功缓存并标记「可能过期」）；Schema 或语义失败 → `PLUGIN_REGISTRY_INDEX_INVALID`（**不得**覆盖上次有效缓存）。
- 缓存 `updatedAt` 回退（新索引早于缓存）视为回滚攻击，**应当**拒绝并保留缓存，提示 `PLUGIN_REGISTRY_INDEX_INVALID`。
- `rushhush-server` 经 `plugins.registry_url` 同步索引时遵循同一校验；`plugins.allow_official_fallback=false`（默认）时自定义源不可用**不得**静默回退官方源。

---

## 7. 默认官方插件库（官网托管）与 `rushhush-plugins` 源码仓

### 7.1 发布位置与目录结构

- **默认官方插件库入口**：**`https://rushhush.github.io/plugins/index.json`**（官网页面 `https://rushhush.github.io/plugins`，由官网仓库 `RushHush/rushhush.github.io` 部署于根域名无子目录）。
- **官方插件源码存档与 Release 构建**：`RushHush/rushhush-plugins`（仅维护官方插件源码、图标、打包脚本与跨平台 CI / Release 构建，不托管 GitHub Pages 或 `index.json`）。

官网仓库 `RushHush/rushhush.github.io` 中的插件库目录：

```text
rushhush.github.io/
├── .github/workflows/
│   ├── ci.yml                      # PR/push：插件库校验 + typecheck + build
│   └── pages.yml                   # main：校验并部署至 https://rushhush.github.io/
├── public/plugins/
│   ├── index.json                  # 构建生成，禁止手工编辑（/plugins/index.json）
│   ├── packages/<id>/<version>/    # 可选：托管于官网的已签名 .rhplugin 包（也可指向 rushhush-plugins Release）
│   ├── keys/
│   │   ├── official.json           # 官方公钥列表（keyId / publicKey / status），与客户端内置值对应
│   │   └── revoked.json            # 吊销列表（可空）
│   └── schemas/                    # 自 rushhush-docs 同步的 Schema 快照（含来源 commit）
└── scripts/registry/
    ├── _spec_lib.py                # 纯标准库校验辅助
    ├── build_index.py              # 扫描 packages/ 与 keys/ → 生成 public/plugins/index.json
    └── verify_registry.py          # 复用 §4.5 参考验证流程
```

源码仓库 `RushHush/rushhush-plugins`：

```text
rushhush-plugins/
├── Cargo.toml                      # 官方 Rust Sidecar 插件 Workspace（依赖 rushhush-core）
├── .github/workflows/
│   ├── ci.yml                      # Rust 插件编译与 IPC 集成测试
│   └── release.yml                 # v* 标签跨平台构建并发布 GitHub Release
├── assets/icons/                   # Windows 插件图标资源
├── sources/<id>/                   # 官方收录插件源码
└── scripts/
    └── pack_plugin.py              # 独立、可复现的 .rhplugin 打包与可选 Ed25519 签名
```

Pages 发布产物（站点根即 `https://rushhush.github.io/`）：

```text
plugins/index.json                                              # 构建生成，禁止手工编辑
plugins/packages/<id>/<version>/<id>-<version>.rhplugin         # 可选，与 index.downloadUrl 对应
plugins/schemas/*.schema.json                                   # 公开 Schema 副本
plugins/keys/official.json
```

### 7.2 发布校验流程（`validate.yml` 必须全部通过方可合并）

1. **Schema**：新增/变更的 `.rhplugin` 内 `manifest.json` / `hashes.json` / `signature.json` 与生成的 `index.json` 均通过 `schemas/` 校验。
2. **包验证**：对每个包执行 §4.5 全流程（受信集合 = `keys/official.json` 的 `active` 密钥，`dev=false`），**必须**通过；`signatureStatus` 必须为 `verified`。
3. **路径一致性**：包路径 `plugins/<id>/<version>/<id>-<version>.rhplugin` 中的 `<id>`、`<version>` 与清单一致。
4. **不可变性**：已发布的 `(id, version)` **禁止**修改包内容（`sha256` 变化即拒绝）；问题版本只能新发 `PATCH` 并将旧版本 `yanked: true`。
5. **版本规则**：`version` 为合法 SemVer，且同一 `id` 新版本 > 已发布最高版本；`minDesktopVersion` / `minServerVersion` 不得高于当前已发布宿主稳定版。
6. **索引生成与比对**：`build_index.py` 重新生成 `index.json`，与 PR 中若有提交的副本逐字节一致；`updatedAt` ≥ 上一版；`(id, version)` 唯一；§6.2 全部规则。
7. **权限审阅**：新增 `permissions` 中的 `net.http` / `ipc.control` / `net.local_loopback`，以及任何 `kind=sidecar` 条目，**必须**经 CODEOWNERS 人工批准。
8. **密钥安全**：`keys/official.json` 不得包含测试密钥（`test-key.json` 的 `keyId`）；私钥仅在受保护的 `publish` 环境（Environment secret）中可用，PR 校验作业**不得**接触私钥。
9. **下载可达性**（`publish.yml` 部署后）：对 `index.json` 每个 `downloadUrl` 发起 `HEAD`/`GET`，`Content-Length` 等于 `size`，抽样重算 `sha256`。

### 7.3 自建插件库

自托管服务端可将 `plugins.registry_url` 指向任何符合本文 `index.json` Schema 的 HTTPS 地址；公钥通过 `plugins.trusted_public_keys` 配置，并经客户端用户确认后才受信。

---

## 8. 错误码速查

完整表见 [`error-codes.md`](./error-codes.md)「插件包、签名与插件库错误」。

| 场景 | 错误码 |
| :--- | :--- |
| ZIP 损坏 / 缺必需文件 / 加密或不支持的压缩 | `PLUGIN_PACKAGE_INVALID` |
| Zip Slip / 非法路径 / 符号链接 / 重复条目 | `PLUGIN_PACKAGE_UNSAFE_PATH` |
| 体积、条目数、压缩比超限 | `PLUGIN_PACKAGE_TOO_LARGE` |
| `manifest.json` 非法 | `PLUGIN_MANIFEST_INVALID` |
| `apiVersion` 不是 `1`/`2` | `PLUGIN_API_VERSION_UNSUPPORTED` |
| `hashes.json` 非法 | `PLUGIN_HASHES_INVALID` |
| 包内文件与 `hashes.json` 键集合不一致 | `PLUGIN_FILE_SET_MISMATCH` |
| SHA-256 / 大小不符（文件或整包） | `PLUGIN_HASH_MISMATCH` |
| 缺少 `signature.json`（非开发者模式） | `PLUGIN_SIGNATURE_MISSING` |
| 签名格式非法 / 验签失败 / `keyId` 与公钥不符 | `PLUGIN_SIGNATURE_INVALID` |
| 公钥未受信 | `PLUGIN_SIGNATURE_UNTRUSTED_KEY` |
| 公钥已吊销 | `PLUGIN_SIGNATURE_KEY_REVOKED` |
| 用户拒绝信任自定义公钥 | `PLUGIN_TRUST_DENIED` |
| 宿主/平台/架构不支持 | `PLUGIN_PLATFORM_UNSUPPORTED` |
| 宿主版本低于 `min*Version` | `PLUGIN_VERSION_INCOMPATIBLE` |
| 索引条目与包内容不一致 | `PLUGIN_INDEX_MISMATCH` |
| 插件库不可达 / 超时 | `PLUGIN_REGISTRY_UNAVAILABLE` |
| 插件库 URL 非法 | `PLUGIN_REGISTRY_URL_INVALID` |
| `index.json` 非法 / 语义错误 | `PLUGIN_REGISTRY_INDEX_INVALID` |
| `index.json` `schemaVersion` 不支持 | `PLUGIN_REGISTRY_SCHEMA_UNSUPPORTED` |
| 插件库中无此插件/版本 | `PLUGIN_NOT_FOUND` |
| 下载失败（非 2xx / 中断 / 超限） | `PLUGIN_DOWNLOAD_FAILED` |

---

## 9. 样例、测试向量与本地校验

```text
specs/fixtures/plugin-v2/
├── manifest-v2/{valid,invalid}/        # wasm / web-extension / sidecar 正例与 25+ 反例
├── manifest-v1/{valid,invalid}/        # V1 遗留清单（含 rushhush.easytier）
├── hashes/{valid,invalid}/
├── signature/{valid,invalid}/
├── registry-index/{valid,invalid,invalid-semantic}/   # 官方库样例（official-sample.json）
├── signed-package/                     # 完整已签名样例包源目录 + signing-input.json 规范化期望值
└── test-key.json                       # 仅测试用 Ed25519 密钥（禁止在发行构建中受信）
```

```bash
python scripts/validate_plugin_specs.py                      # CI 同款校验（仅需标准库）
python scripts/validate_plugin_specs.py --generate-fixtures  # 重新生成派生样例（hashes/signature/index 样例）
pip install jsonschema                                       # 可选：启用第二校验引擎，两者结果必须一致
```

脚本检查：①Schema 可解析且 `$ref`/`pattern` 有效；②所有 `valid` 样例通过、`invalid` 样例被拒（内置标准库校验器；已安装 `jsonschema` 时双引擎一致）；③`signed-package` 的摘要、规范化输入与 Ed25519 签名（纯 Python RFC 8032 实现；已安装 `cryptography` 时交叉验证）；④§4.5 参考验证器对 25+ 个正反向量返回**精确的**错误码（篡改载荷 / 清单、缺失签名、公钥未受信 / 吊销、可延展签名、Zip Slip、版本/平台不兼容、索引不一致等）；⑤V1→V2 归一化；⑥`README` 链接。

> 样例文件按字节参与摘要与签名，仓库通过 `.gitattributes`（`specs/fixtures/** -text`）禁止换行符转换。修改 `signed-package/` 下载荷后必须运行 `--generate-fixtures`。

---

## 10. 版本与演进策略

- 本文 Schema 的 `$id` 位于 `https://rushhush.github.io/rushhush-docs/schemas/`；`schemaVersion` / `apiVersion` 为破坏性变更的唯一开关。
- **向后兼容的增量**（新增可选字段、新增枚举值）：必须同时提升文档并通知 `rushhush-server` / `rushhush-desktop` 仓库；因 `additionalProperties: false`，旧宿主会拒绝含新字段的清单，因此新增字段**只能**随新的 `apiVersion` / `schemaVersion` 发布，或使用 `x-` 前缀扩展。
- **保留项**：`kind: audio-dsp`（V2.5）、`platforms: web|mobile`、`ui.slots` 的 V2 槽位语义实现、`media` 相关帧（`kind=7/8/9`）均在本期仅占位。
- **范围外**：权限运行时授权 UI、`roomPlugins` 信任弹窗与 `web-extension` Bridge（Phase 2B，见 [`plugin-bridge-sdk.md`](./plugin-bridge-sdk.md)）；REST/OpenAPI 对 `pluginRegistryUrl` / `pluginTrustedKeys` 字段的契约见 [`openapi.yaml`](./openapi.yaml) `ServerInfo` / `ServerSettings`（rushhush-docs#2）。
