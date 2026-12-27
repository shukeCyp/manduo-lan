---
name: manduo-lan
description: 漫哚内网工具。用户提到漫哚、内网 TTS、ElevenLabs 内网配音、默认音色、查询内网 GPU 或用自己的 Blender 渲染农场提交、跟踪、下载和取消任务时使用。也用于安装或修改这两个内网服务的个人配置。
---

# 漫哚内网工具

使用本目录的 `scripts/manduo.py`，下文用 `M` 表示 `python3 -X utf8 "<本 Skill 的绝对目录>/scripts/manduo.py"`。Windows 可用 `py -3 -X utf8`。在用户项目目录运行，所有素材和结果使用绝对路径。调用前读取当前配置，仅在明确要求保存时修改默认值。

## 首次安装和设置

- 固定配置为 `~/.config/manduo-lan/config.json`，Windows 为 `%USERPROFILE%\.config\manduo-lan\config.json`，UTF-8。两个服务都使用内网 IPv4 直连，无需 API Key。默认已内置内网服务地址：TTS 为 `http://192.168.10.132:8787`，Blender 渲染农场为 `http://192.168.10.132:8765`。文本可能转到 ElevenLabs，场景可能传到远程 GPU。
- 若没有配置，默认直接使用内置内网地址，不需要向用户询问地址（仅当用户明确要改地址或提供 `lan.local.json` 时才覆盖）。直接执行 `M voices` 和 `M models` 查询服务。
- 给用户展示实际音色及模型，邀请选择音色、模型、语言、输出格式、稳定度及该模型支持的参数。可以提出推荐值，等用户选择。交互终端可直接运行 `M setup`（默认跳过地址填写，如需改地址可加 `--ask-urls`）。Agent 代装时在确认后运行以下命令，替换所有占位符。若仍在仓库根目录，可改用 `python3 install.py` 替换 `M setup`，它会同时安装 Skill 并检查连接。
- `M setup --non-interactive --voice 音色名或ID --model 模型ID --language "" --format mp3_44100_128 --stability 0.5 --similarity-boost 0.75`（如需覆盖默认地址再补充 `--tts-url` 和 `--farm-url`）。设置后执行 `M doctor`。默认测试只检查元数据、GPU 和 20 字节传输，不合成、不渲染。
- 连接失败时指出受影响的服务。另一个服务可独立使用。不要把个人配置、素材或账号信息提交到公开仓库。

## 配音

- 确认文本和输出路径，未指定参数时沿用配置。使用 `M tts --file "/项目/旁白.txt" -o "/项目/旁白.mp3"`。短文本可用 `--text "欢迎使用漫哚"`。可先加 `--dry-run` 查看参数。每次 1–5000 字，长文本按段落分批并编号，避免截断。
- 仅本次更改可传 `--voice`、`--model`、`--language zh`、`--format`、`--stability`。空语言自动检测。用 `M models` 查看格式及后缀，输出路径必须对应 mp3、pcm 或 ulaw。
- V4 对应 `eleven_v4_exp_baseref_pi`，支持稳定度和 `--similarity-boost`（均为 0–1）。V3 仅调稳定度。经典模型还支持 `--speed`（0.7–1.2）、`--style`（0–1）和 `--speaker-boost` 或 `--no-speaker-boost`。不擅自切换模型或重试可能扣费的请求。
- 返回实际保存位置和字节数。只有明确要求试听、生成或试渲时才调用消耗额度的功能。

## Blender 镜头任务渲染（严禁单帧渲染）

> **重要规则：严禁单帧渲染，严禁写循环逐帧提交！** 渲染农场已关闭单帧模式，只传单帧会直接报错（HTTP 422）。每个 `.blend` 场景镜头必须作为 **1 个完整镜头任务** 一次提交，由单台 GPU 节点在同一个 Blender 进程内连渲全部帧并打包 `.zip` 返回；多个镜头直接并发提交多个镜头任务，多台节点会自动并行处理不同镜头。

1. 用 `M pool` 查看在线节点。只提交用户指定且可信、已打包外部资源的 `.blend`（最多 1 GiB）。兼容 Blender 5.2.4，禁用自动脚本、合成器、序列编辑器、多视图和 Freestyle。**所有任务分配与调度完全由主控服务控制，调用方无权指定节点或 GPU 型号**。无在线节点时请提醒用户确认子电脑已运行 `render-node.exe` 上线，仅明确要求排队时加 `--queue`。
2. **默认整镜头连渲**（推荐，按 `.blend` 场景自带起止帧在单进程内一次渲完）：
   `M render "/项目/EP02_S08.blend" --engine eevee --samples 24 --width 1080 --height 1920 -o "/项目/EP02_S08.zip" --extract-dir "/项目/EP02_S08_frames"`
   - 如只需渲染指定帧段，**必须同时传 `--frame` 和 `--frame-end`**（可选 `--frame-step`），例如 `--frame 1 --frame-end 150`。**禁止单独传 `--frame`**。
   - 省略参数沿用配置。无需传 `--gpu`（任务完全由主控服务自动调度分配），支持 `cycles`、`eevee`、`workbench`。可传 `--width 1920 --height 1080 --scale 100 --camera Camera --transparent`。只有 Cycles 支持 `--denoise` 和 `--seed`。布尔参数可加 `no-` 前缀关闭。
3. **多镜头并行提交（推荐）**：有多个 `.blend` 镜头时，先逐个用 `--no-wait` 提交全部镜头（记下每个镜头返回的任务 ID），让多台 GPU 节点同时各跑一个镜头，再用 `M status ID` 跟踪进度，完成后用 `M result ID --wait 3600 -o "/项目/镜头.zip" --extract-dir "/项目/镜头_frames"` 下载并解压 PNG 序列（`0001.png`、`0002.png`…）。默认每 4 秒轮询，最多等待 3600 秒；服务端结果保留 72 小时。
4. 上传超时先查 `M jobs`，避免重复提交。失败时报告服务的 `error`，不自行改引擎。仅在用户明确指定要取消的任务时执行 `M cancel ID`。共享队列中可能有其他电脑的任务。
5. 成功后报告 ZIP 保存路径（及解压目录/帧数）、字节数、实际显卡和任务 ID。已有文件不会覆盖。
