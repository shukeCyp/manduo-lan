# 漫哚内网工具

一个给 Codex 用的 Skill。安装后可以让 Agent 使用你的内网 TTS 服务生成配音，或把打包好的 Blender 场景一次提交给内网渲染农场，下载一份 PNG 序列 ZIP。

> 帮我用默认音色把旁白.txt 合成旁白.mp3，再用 EEVEE 渲染完整的海岛.blend，采样 24，输出 1080×1920，下载 ZIP 并解压到 frames 目录。

## 安装

需要 Python 3.9 或更新版本，只用标准库。请先连接内网，并确保内网 TTS 与渲染服务在线。默认已内置内网服务地址（TTS：`http://192.168.10.132:8787`，Blender 农场：`http://192.168.10.132:8765`），无需手动填写。

1. [下载 ZIP](https://github.com/shukeCyp/manduo-lan/archive/refs/heads/main.zip) 并解压。macOS 双击 **安装.command**，Windows 双击 **安装.bat**。也可在解压目录执行下方命令。
2. 安装程序会自动使用默认内网服务地址。根据实时列表选择音色和模型，再选择语言、音频格式及相应参数。也能直接输入自定义音色 ID。如需更改服务地址，可加 `--ask-urls` 或 `--tts-url` / `--farm-url`。
3. 安装程序保存配置，检查音色、模型、在线显卡和小文件上传。检查不会生成配音或提交渲染。完成后在 Codex 新开会话，输入「用漫哚内网工具检查连接」。

```sh
git clone https://github.com/shukeCyp/manduo-lan.git
cd manduo-lan
python3 install.py
```

### 让 Agent 代装

复制下方一句话即可，无需手动填写地址。每台电脑可以有不同的音色和参数。

> 请从 https://github.com/shukeCyp/manduo-lan 安装「漫哚内网工具」。请先列出可用音色和模型，等我选好音色和参数再保存，最后只做连接检查。

Agent 请先阅读 [SKILL.md](skills/manduo-lan/SKILL.md)，用 `voices` 和 `models` 查询服务。确认用户的选择后执行 `python3 install.py --non-interactive --voice "音色名或ID" --model "模型ID"`，按需补充参数（如需替换默认地址可加 `--tts-url` 和 `--farm-url`）。单独复制 Skill 目录时，第一次使用要运行 `setup`。

## 固定配置

| 内容 | 位置 |
| --- | --- |
| macOS、Linux 配置 | `~/.config/manduo-lan/config.json` |
| Windows 配置 | `%USERPROFILE%\.config\manduo-lan\config.json` |
| Skill 默认目录 | `~/.codex/skills/manduo-lan/`，支持 `CODEX_HOME` |

用文本编辑器修改 UTF-8 JSON 即可，下次调用生效。重新运行安装程序可以更改设置，回车保留当前值。每次命令行覆盖只影响本次调用。请勿将个人配置、素材或账号信息上传至公开仓库。

- `tts.url` 和 `render.url` 填服务根地址。仅接受私网或回环 IPv4，绕过系统代理，不跟随重定向。支持本项目约定的免 API Key 服务。
- `tts.voice_id` 填音色 ID 或名称，`model_id` 填模型 ID，`language_code` 留空表示自动检测。V4 Exp 对应 `eleven_v4_exp_baseref_pi`，支持 `stability` 和 `similarity_boost`。经典模型额外支持 `speed`、`style` 和 `use_speaker_boost`。
- `render` 默认值为 `engine=cycles`、`samples=32`，默认整场景连渲（`all_frames=true`，打包输出 `.zip`，**不支持单帧提交**）。**任务调度与节点分配完全由主控服务控制，调用方无需也不能指定 GPU/节点**；支持 Cycles、EEVEE、Workbench。宽高须同时指定；如需指定帧段，须同时传 `--frame` 与 `--frame-end`。
- 直连内网仅表示客户端的连接方式。合成服务可能向 ElevenLabs 发送文本，农场可能向云端 GPU 发送场景。只向可信服务提交可共享的内容。

## 命令行小测试

在仓库根目录执行。以下命令不消耗合成或渲染额度。将海岛.blend 替换为本地工程路径。

```sh
M=skills/manduo-lan/scripts/manduo.py
python3 "$M" doctor
python3 "$M" tts --text "欢迎使用漫哚" -o test.mp3 --dry-run
python3 "$M" render 海岛.blend --dry-run
```

## 一个场景，一个任务

同一场景里切换 8 个机位，默认只上传一次主工程。把运镜和切镜保留在工程时间线上，打包外部资源，省略帧范围和 `--camera`。例如 24 fps、时长 60 秒、步长为 1 的场景，主控只接收一个任务，返回包含 1,440 张 PNG 的 ZIP。旧配置里的相机和帧段不会覆盖工程时间线。只有需要固定相机时才指定 `--camera`。

`render --dry-run` 在本地检查文件和请求参数，显示将要提交的任务数和参数，不联网、不读取 Blender 内部场景。下面的命令会实际使用服务。

```sh
python3 "$M" tts --file 旁白.txt -o 旁白.mp3
python3 "$M" render 海岛.blend --engine eevee --samples 24 -o 海岛.zip --extract-dir 海岛_frames
```

多个独立场景各提交一次。指定试渲范围时，在同一条命令里加 `--frame 1 --frame-end 48`，有效帧数至少为 2。使用 `--no-wait` 时省略 `-o` 和 `--extract-dir`，保存任务 ID，之后用 `result ID --wait 3600 -o 海岛.zip --extract-dir 海岛_frames` 下载。下载失败沿用原 ID，提交时连接中断先查 `jobs`，避免重复提交。更多选项见 `tts --help` 和 `render --help`。

## 服务接口与测试

| 服务 | 需要的接口 |
| --- | --- |
| TTS | GET `/api/voices`、`/api/models`，POST `/api/tts` 接收 JSON 并返回音频流 |
| Blender | GET `/v1/pool`，POST `/v1/check`，GET 和 POST `/v1/jobs`，GET 和 DELETE `/v1/jobs/{id}`，GET `/v1/jobs/{id}/result` |

用 `python3 -m unittest discover -s tests -v` 运行离线测试。测试使用临时配置和本机模拟服务，无需连接真实农场。
