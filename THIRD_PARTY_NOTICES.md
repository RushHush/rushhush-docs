# Third-Party Notices

RushHush 发行包包含或调用以下开源组件，特此声明并保留其原始许可证与源码来源：

## EasyTier (`easytier-core` / `libeasytier_ffi`)
- **License**: GNU Lesser General Public License v3.0 (LGPL-3.0)
- **Source**: https://github.com/EasyTier/EasyTier
- **Integration**:
  - `rushhush-server` 与 `rushhush-desktop` 以**独立可执行文件 Sidecar** 形式随包分发并通过本地 IPC/RPC 调用，用户可自行替换为同协议兼容版本。
  - `rushhush-mobile` 以**动态库（`.so` / `.framework`）**形式集成。
- **Modifications**: （如未修改则注明 `Unmodified upstream release`；若有修改需提供对应补丁或源码链接。）

## Pion WebRTC (`github.com/pion/webrtc/v4`)
- **License**: MIT License
- **Source**: https://github.com/pion/webrtc
- **Integration**: Go 库依赖，直接静态编译进 `rushhush-server`，提供纯 Go Opus 音频 SFU 与 WebRTC 转发能力（零外部二进制依赖）。

## CertMagic
- **License**: Apache License 2.0
- **Source**: https://github.com/caddyserver/certmagic
- **Integration**: Go 库依赖，用于可选自动 HTTPS/TLS 证书申请与续期。

## RNNoise & Web Audio Noise Suppressor (`@sapphi-red/web-noise-suppressor` / `nnnoiseless`)
- **License**: MIT License / BSD-3-Clause
- **Source**: https://github.com/sapphi-red/web-noise-suppressor / https://github.com/jneem/nnnoiseless
- **Integration**: Web 端以单线程 WASM AudioWorklet 按需加载；Desktop 端以纯 Rust 库静态编译进 `rushhush-desktop`。

## DeepFilterNet3 (`deep-filter-rt`)
- **License**: MIT License OR Apache License 2.0
- **Source**: https://gitlab.com/chpio/voice-filter （基于 https://github.com/Rikorose/DeepFilterNet）
- **Integration**: Desktop 端原生强力降噪后端（纯 Rust 推理 + 内嵌 DeepFilterNet3 模型）。

## CPAL (`cpal`)
- **License**: Apache License 2.0
- **Source**: https://github.com/RustAudio/cpal
- **Integration**: Desktop 端跨平台原生音频采集与回放库。
