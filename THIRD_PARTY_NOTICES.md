# Third-Party Notices

RushHush 发行包包含或调用以下开源组件，特此声明并保留其原始许可证与源码来源：

## EasyTier (`easytier-core` / `libeasytier_ffi`)
- **License**: GNU Lesser General Public License v3.0 (LGPL-3.0)
- **Source**: https://github.com/EasyTier/EasyTier
- **Integration**:
  - `rushhush-server` 与 `rushhush-desktop` 以**独立可执行文件 Sidecar** 形式随包分发并通过本地 IPC/RPC 调用，用户可自行替换为同协议兼容版本。
  - `rushhush-mobile` 以**动态库（`.so` / `.framework`）**形式集成。
- **Modifications**: （如未修改则注明 `Unmodified upstream release`；若有修改需提供对应补丁或源码链接。）

## LiveKit Server (`livekit-server`)
- **License**: Apache License 2.0
- **Source**: https://github.com/livekit/livekit
- **Integration**: `rushhush-server` 发行包中作为独立子进程托管，未修改上游源码。

## CertMagic
- **License**: Apache License 2.0
- **Source**: https://github.com/caddyserver/certmagic
- **Integration**: Go 库依赖，用于可选自动 HTTPS/TLS 证书申请与续期。
