# 漫哚内网工具

这是一个给 Codex 用的 Blender 渲染农场 Skill。它把打包好的场景提交到内网农场，跟踪任务进度，并下载、解压 PNG 序列 ZIP。默认每个场景只提交一次，保留时间线上的多机位切换。

> 帮我用 EEVEE 渲染完整的海岛.blend，采样 24，输出 1080×1920，下载 ZIP 并解压到 frames 目录。

## 安装

需要 Python 3.9 或更新版本，只用标准库。请先连接内网，并确保渲染农场在线。默认地址为 `http://192.168.10.132:8765`，无需 API Key。

[下载 ZIP](https://github.com/shukeCyp/manduo-lan/archive/refs/heads/main.zip) 并解压。macOS 双击 **安装.command**，Windows 双击 **安装.bat**。也可用 Git 克隆仓库并安装。

```sh
git clone https://github.com/shukeCyp/manduo-lan.git
cd manduo-lan
python3 install.py
```

安装程序自动保存配置，检查在线节点、队列和 20 字节的测试上传，不提交渲染。完成后在 Codex 新开会话，输入「用漫哚内网工具查看在线 GPU」。

若需更改地址，运行 `python3 install.py --ask-urls` 按提示输入，或用 `--farm-url` 直接指定。安装程序也支持环境变量 `MANDUO_FARM_URL`。未指定地址且尚无用户配置时，安装程序会优先读取仓库根目录 `lan.local.json` 的 `farm` 字段。

### 让 Agent 代装

复制下方一句话即可。

> 请从 https://github.com/shukeCyp/manduo-lan 安装「漫哚内网工具」，检查 Blender 渲染农场连接，告诉我有哪些在线 GPU，不要提交渲染。

Agent 请先阅读 [SKILL.md](skills/manduo-lan/SKILL.md)，在仓库根目录执行 `python3 install.py`。若已手动复制 Skill 目录，用 `setup` 保存配置，再用 `doctor` 检查连接。

## 固定配置

| 内容 | 位置 |
| --- | --- |
| macOS、Linux 配置 | `~/.config/manduo-lan/config.json` |
| Windows 配置 | `%USERPROFILE%\.config\manduo-lan\config.json` |
| Skill 默认目录 | `~/.codex/skills/manduo-lan/`，支持 `CODEX_HOME` |

没有配置文件时，`doctor` 和渲染命令直接使用内置农场地址。已有配置只读取 `render`，重新安装或运行 `setup` 时只保留这个配置项。用文本编辑器修改 UTF-8 JSON 后，下次调用生效。`render` 命令行参数只影响本次渲染。请勿将个人配置、素材或账号信息上传至公开仓库。

- `render.url` 填农场根地址。仅接受私网或回环 IPv4，绕过系统代理，不跟随重定向。农场可能向云端 GPU 发送场景，只向可信服务提交可共享的内容。
- `render.engine` 默认为 `cycles`，也支持 `eevee` 和 `workbench`。`render.samples` 默认为 `32`。自定义分辨率时，须同时指定宽高。
- 主控负责调度任务并分配 GPU 和节点。默认渲染完整场景（`all_frames=true`），**不支持单帧提交**。

## 命令行小测试

在仓库根目录执行。以下命令不提交渲染。将海岛.blend 替换为本地工程路径。

```sh
M=skills/manduo-lan/scripts/manduo.py
python3 "$M" doctor
python3 "$M" render 海岛.blend --dry-run
```

## 一个场景，一个任务

同一场景里切换 8 个机位，默认只上传一次主工程。把运镜和切镜保留在工程时间线上，打包外部资源，省略帧范围和 `--camera`。例如 24 fps、时长 60 秒、步长为 1 的场景，主控只接收一个任务，返回包含 1,440 张 PNG 的 ZIP。旧配置里的相机和帧段不会覆盖工程时间线。只有需要固定相机时才指定 `--camera`。

`render --dry-run` 在本地检查文件和请求参数，显示将要提交的任务数和参数，不联网、不读取 Blender 内部场景。请确认外部资源已打包，且工程文件不超过 32 GiB。下面的命令会实际提交渲染。

```sh
python3 "$M" render 海岛.blend --engine eevee --samples 24 --width 1080 --height 1920 -o 海岛.zip --extract-dir frames
```

多个独立场景各提交一次。指定试渲范围时，在同一条命令里加 `--frame 1 --frame-end 48`，按步长计算的有效帧数须为 2–5000。更多选项见 `render --help`。

长任务可用 `--no-wait` 替代 `-o` 和 `--extract-dir`。记下任务 ID，用 `status ID` 跟踪进度，之后用 `result ID --wait 3600 -o 海岛.zip --extract-dir frames` 下载。下载失败沿用原 ID，提交时连接中断先查 `jobs`，避免重复提交。

## 服务接口与测试

| 操作 | 农场接口 |
| --- | --- |
| 检查节点和传输 | GET `/v1/pool`，POST `/v1/check` |
| 列出或提交任务 | GET 和 POST `/v1/jobs` |
| 查询或取消任务 | GET 和 DELETE `/v1/jobs/{id}` |
| 下载结果 | GET `/v1/jobs/{id}/result` |

用 `python3 -m unittest discover -s tests -v` 运行离线测试。测试使用临时配置和本机模拟服务，无需连接真实农场。
