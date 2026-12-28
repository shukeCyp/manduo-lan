"""漫哚内网工具 — Python 3.9+，只使用标准库。"""

import argparse
import hashlib
import http.client
import ipaddress
import json
import os
import re
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.parse import urlencode, urlsplit

CONFIG = Path.home() / ".config" / "manduo-lan" / "config.json"
DEFAULT_TTS_URL = "http://192.168.10.132:8787"
DEFAULT_FARM_URL = "http://192.168.10.132:8765"
WEB3 = "eleven_v3"
WEB4 = "eleven_v4_exp_baseref_pi"
VOICE_DEFAULTS = {
    "language_code": "",
    "output_format": "mp3_44100_128",
    "stability": 0.5,
    "similarity_boost": 0.75,
    "speed": 1.0,
    "style": 0.0,
    "use_speaker_boost": True,
}
RENDER_DEFAULTS = {"engine": "cycles", "samples": 32}
GPU_CHOICES = ("auto",)
NETWORKS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")))
ERRORS = (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, RuntimeError)


def show(data):
    print(json.dumps(data, indent=2, ensure_ascii=False), flush=True)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def base(value):
    url = urlsplit(value.strip())
    msg = "请填写内网 IPv4 地址，格式为 http://<IP>:<端口>，可带 /docs"
    check(
        url.scheme in ("http", "https")
        and url.hostname
        and url.username is None
        and url.path.rstrip("/") in ("", "/docs")
        and not url.query
        and not url.fragment,
        msg,
    )
    check(any(ipaddress.ip_address(url.hostname) in net for net in NETWORKS), msg)
    check(url.port != 0, msg)
    return f"{url.scheme}://{url.netloc}"


def request(host, path, body=None, *, method=None, save=None, timeout=10):
    """直接连接内网地址，不使用代理、不跟随重定向、不重试提交。"""
    url = urlsplit(base(host))
    connection = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = connection(url.hostname, url.port, timeout=timeout)
    headers = {}
    if isinstance(body, dict):
        body = json.dumps(body, ensure_ascii=False).encode()
        headers["Content-Type"] = "application/json"
    elif body is not None:
        headers["Content-Type"] = "application/octet-stream"
        if not isinstance(body, bytes):
            headers["Content-Length"] = str(os.fstat(body.fileno()).st_size)
    try:
        conn.request(method or ("GET" if body is None else "POST"), path, body, headers)
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            detail = response.read(1024).decode(errors="replace")
            raise RuntimeError(f"{path.split('?')[0]} HTTP {response.status} {detail}")
        if response.status == 204 and method == "DELETE":
            return {"ok": True}
        if save:
            return save(response)
        data = json.load(response)
        if path.startswith("/v1/jobs?") and body is None and isinstance(data, list):
            return data
        check(isinstance(data, dict) and data.get("ok") is not False, str(data)[:512])
        return data
    finally:
        conn.close()


def destination(path, ext):
    target = Path(path).expanduser().absolute()
    check(target.suffix.lower() == "." + ext, f"请使用 .{ext} 后缀")
    check(not target.exists() and not target.is_symlink(), f"文件已存在，请换路径 {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def download(target, expected=None):
    def write(response):
        kind = response.headers.get_content_type()
        is_zip = target.suffix.lower() == ".zip"
        check(
            kind == "application/octet-stream"
            or (kind == "application/zip" if is_zip else kind.startswith("audio/")),
            f"返回类型异常 {kind}",
        )
        length = response.getheader("Content-Length")
        with target.open("xb") as output:
            try:
                first = response.read(65536)
                check(first, "输出为空")
                if is_zip:
                    check(first.startswith(b"PK\x03\x04"), "结果不是 ZIP 序列包")
                if target.suffix.lower() == ".mp3":
                    check(
                        first.startswith(b"ID3")
                        or (len(first) >= 2 and first[0] == 255 and first[1] & 224 == 224),
                        "返回内容不是 MP3",
                    )
                output.write(first)
                while block := response.read(1024 * 1024):
                    output.write(block)
                size = output.tell()
                for count in (expected, length):
                    check(count is None or int(count) == size, "下载字节数不符")
                output.flush()
            except BaseException:
                output.close()
                target.unlink(missing_ok=True)
                raise
        return {"path": str(target), "bytes": size}

    return write


def extract_frames(zip_path, folder):
    dest = Path(folder).expanduser().absolute()
    dest.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            name = Path(member.filename).name
            check(
                name == member.filename and name.lower().endswith(".png") and "/" not in name and "\\" not in name,
                f"压缩包内存在非法条目 {member.filename}",
            )
            out = dest / name
            check(not out.exists() and not out.is_symlink(), f"解压目标已存在，请换目录 {out}")
            with zf.open(member) as src, out.open("xb") as dst:
                while chunk := src.read(1024 * 1024):
                    dst.write(chunk)
            count += 1
    return {"extract_dir": str(dest), "frames": count}


def settings():
    check(CONFIG.is_file(), f"请先运行 setup 配置 {CONFIG}")
    data = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    check(
        isinstance(data, dict) and all(isinstance(data.get(k), dict) for k in ("tts", "render")),
        f"请检查配置 {CONFIG}",
    )
    if not data["tts"].get("url"):
        data["tts"]["url"] = DEFAULT_TTS_URL
    if not data["render"].get("url"):
        data["render"]["url"] = DEFAULT_FARM_URL
    return data


def render_settings():
    return settings()["render"] if CONFIG.is_file() else dict(RENDER_DEFAULTS, url=DEFAULT_FARM_URL)


def save_settings(data):
    CONFIG.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile("w", dir=CONFIG.parent, delete=False, encoding="utf-8") as out:
        temp = Path(out.name)
        json.dump(data, out, ensure_ascii=False, indent=2)
        out.write("\n")
    try:
        temp.replace(CONFIG)
    finally:
        temp.unlink(missing_ok=True)
    print(f"配置已保存至 {CONFIG}")


def choose(label, rows, key, default=None, custom=False):
    print(f"\n{label}")
    for i, row in enumerate(rows, 1):
        info = row.get("labels", {})
        print(i, row.get("name") or row.get("label"), info.get("gender", ""), info.get("description", ""))
    while True:
        tip = "编号或音色 ID" if custom else "编号"
        value = input(tip + (f" [{default or '自动'}]" if default is not None else "") + " > ").strip()
        if not value and default is not None:
            return default
        if value.isdecimal() and 1 <= int(value) <= len(rows):
            return rows[int(value) - 1][key]
        if custom and value and not value.isdecimal():
            return value
        print("请选择列表中的编号")


def ask(label, previous=""):
    return input(f"{label} [{previous}] > ").strip() or str(previous)


def number(label, current, lo=0, hi=1):
    while True:
        try:
            val = float(ask(f"{label} ({lo}–{hi})", current))
            if lo <= val <= hi:
                return val
        except ValueError:
            pass
        print("请输入范围内的数字")


def voice_params(options):
    model = options["model_id"]
    keys = ["model_id", "voice_id", "output_format", "stability"]
    if model != WEB3:
        keys.append("similarity_boost")
    if model not in (WEB3, WEB4):
        keys.extend(("speed", "style", "use_speaker_boost"))
    if options["language_code"]:
        check(re.fullmatch("[a-z]{2}", options["language_code"]), "语言代码应为两个小写字母")
        keys.append("language_code")
    for key in ("stability", "similarity_boost", "speed", "style"):
        if key in keys:
            lo, hi = (0.7, 1.2) if key == "speed" else (0, 1)
            check(
                type(options[key]) in (float, int) and lo <= options[key] <= hi,
                f"{key} 应为 {lo}–{hi} 的数字",
            )
    check(isinstance(options["use_speaker_boost"], bool), "use_speaker_boost 应为布尔值")
    check(options["voice_id"].strip() and model.strip(), "请先选择音色与模型")
    return {k: options[k] for k in keys}


def override(options, args):
    return {
        k: getattr(args, k, None) if getattr(args, k, None) is not None else v for k, v in options.items()
    }


def setup(args):
    old = settings() if CONFIG.is_file() else {"tts": {}, "render": {}}
    tts = dict(VOICE_DEFAULTS, voice_id="", model_id="") | old["tts"]
    farm = RENDER_DEFAULTS | old["render"]
    interactive = not args.non_interactive
    print("漫哚内网工具 · 内网服务可能将文本和场景转发至云端，请使用可信服务。")
    for service, label, url, default_url in (
        (tts, "TTS", args.tts_url, DEFAULT_TTS_URL),
        (farm, "Blender", args.farm_url, DEFAULT_FARM_URL),
    ):
        prev = url or service.get("url") or default_url
        service["url"] = base(ask(label + " 内网地址或文档链接", prev) if (interactive and args.ask_urls) else prev)
        if interactive and not args.ask_urls:
            print(f"{label} 服务地址: {service['url']}")
    meta = request(tts["url"], "/api/models")
    voices = request(tts["url"], "/api/voices")["voices"]
    tts = override(tts, args)
    default_model = tts["model_id"] or meta.get("default_model") or ""
    if interactive:
        tts["voice_id"] = choose("默认音色", voices, "voice_id", tts["voice_id"] or None, True)
        tts["model_id"] = choose("合成模型", meta["models"], "id", default_model or None)
        tts["language_code"] = choose("语言", meta["languages"], "code", tts["language_code"])
        tts["output_format"] = choose("音频格式", meta["output_formats"], "id", tts["output_format"])
        tts["stability"] = number("稳定度", tts["stability"])
        if tts["model_id"] != WEB3:
            tts["similarity_boost"] = number("相似度", tts["similarity_boost"])
        if tts["model_id"] not in (WEB3, WEB4):
            tts["speed"] = number("语速", tts["speed"], 0.7, 1.2)
            tts["style"] = number("风格强度", tts["style"])
            tts["use_speaker_boost"] = choose(
                "清晰度增强",
                [{"label": "开启", "value": True}, {"label": "关闭", "value": False}],
                "value",
                tts["use_speaker_boost"],
            )
    elif not tts["model_id"] and default_model:
        tts["model_id"] = default_model
    for voice in voices:
        if voice["name"].casefold() == tts["voice_id"].casefold():
            tts["voice_id"] = voice["voice_id"]
            break
    check(tts["model_id"] in [m["id"] for m in meta["models"]], "请选择服务支持的模型")
    check(tts["output_format"] in [f["id"] for f in meta["output_formats"]], "服务不支持此格式")
    show(voice_params(tts))
    save_settings({"tts": tts, "render": farm})


def doctor(data):
    result = {}
    for name, opts in data.items():
        try:
            url = opts["url"]
            if name == "tts":
                choices = request(url, "/api/voices")["voices"]
                meta = request(url, "/api/models")
                params = voice_params(VOICE_DEFAULTS | opts)
                check(any(m["id"] == params["model_id"] for m in meta["models"]), "当前模型不可用")
                check(
                    any(f["id"] == params["output_format"] for f in meta["output_formats"]), "当前格式不可用"
                )
                voice = next(
                    (v["name"] for v in choices if opts["voice_id"] in (v["voice_id"], v["name"])),
                    "自定义音色，未验证",
                )
                result[name] = {
                    "ok": True,
                    "voice": voice,
                    "model": params["model_id"],
                    "format": params["output_format"],
                    "voices": len(choices),
                }
            elif name == "render":
                pool = request(url, "/v1/pool")
                payload = b"render-farm-probe-v1"
                test = request(url, "/v1/check", payload)
                check(
                    test.get("ok")
                    and test["bytes"] == len(payload)
                    and test.get("sha256") == hashlib.sha256(payload).hexdigest(),
                    "传输检查失败",
                )
                result[name] = {
                    "ok": True,
                    "nodes": pool["nodes"],
                    "queue": pool["queue"],
                    "probe_bytes": test["bytes"],
                }
        except ERRORS as error:
            result[name] = {"ok": False, "error": str(error)}
    show(result)
    return int(not all(v["ok"] for v in result.values()))


def speak(args, opts):
    text = args.text if args.text is not None else Path(args.file).read_text(encoding="utf-8-sig")
    check(text.strip() and len(text) <= 5000, "文本应为 1–5000 字符")
    settings = override(VOICE_DEFAULTS | opts, args)
    params = voice_params(settings)
    for key in VOICE_DEFAULTS:
        if getattr(args, key, None) is not None and key not in params and key != "language_code":
            raise ValueError(f"该模型不支持 {key}")
    ext = params["output_format"].split("_")[0]
    check(ext in ("mp3", "ulaw", "pcm"), "不支持的音频格式")
    target = destination(args.output, ext)
    if args.dry_run:
        show(dict(params, characters=len(text), path=str(target)))
        return
    params.update(text=text, endpoint_mode="auto", response_format="audio")
    show(request(opts["url"], "/api/tts", params, save=download(target), timeout=300))


def render_params(args, opts):
    # A saved shot override must not pin a different scene to a single camera or frame.
    defaults = RENDER_DEFAULTS | dict.fromkeys(("width", "height", "scale", "transparent", "seed", "denoise"))
    defaults.update({key: opts[key] for key in defaults if key in opts})
    params = override(dict(defaults, camera=None, frame=None, frame_end=None, frame_step=None), args)
    params = {k: v for k, v in params.items() if v is not None}
    check(params["engine"] in ("cycles", "eevee", "workbench"), "不支持的渲染引擎")
    check(("width" in params) == ("height" in params), "请同时指定宽度和高度")
    has_start = "frame" in params
    has_end = "frame_end" in params
    check(
        has_start == has_end,
        "已关闭单帧渲染：请省略 --frame 默认整场景连渲，或同时指定 --frame 与 --frame-end 连渲帧段",
    )
    if not has_end:
        params["all_frames"] = "true"
    for key, lo, hi in (
        ("frame", 1, 1048574),
        ("frame_end", 1, 1048574),
        ("frame_step", 1, 100),
        ("samples", 1, 4096),
        ("width", 16, 8192),
        ("height", 16, 8192),
        ("scale", 1, 200),
        ("seed", 0, 2147483647),
    ):
        if key in params:
            check(type(params[key]) is int and lo <= params[key] <= hi, f"{key} 范围为 {lo}–{hi}")
    if has_end:
        check(params["frame_end"] >= params["frame"], "结束帧 --frame-end 不能小于起始帧 --frame")
        step = params.get("frame_step", 1)
        count = (params["frame_end"] - params["frame"]) // step + 1
        check(count >= 2, "农场不支持单帧，请调整帧段或步长，确保至少渲染两帧")
        check(count <= 5000, "单次连渲最多支持 5000 帧")
    if "width" in params:
        check(
            params["width"] * params["height"] * params.get("scale", 100) ** 2 <= 8192**2 * 10000,
            "缩放后的像素总数超过限制",
        )
    if "camera" in params:
        check(1 <= len(params["camera"]) <= 128, "相机名称长度应为 1–128")
    if params["engine"] != "cycles":
        check(not {"denoise", "seed"}.intersection(params), "仅 Cycles 支持 denoise 和 seed")
    if params["engine"] == "workbench":
        check(params["samples"] in (1, 5, 8, 11, 16, 32), "Workbench 采样数无效")
    for key in ("transparent", "denoise"):
        if key in params:
            check(type(params[key]) is bool, f"{key} 应为布尔值")
            params[key] = str(params[key]).lower()
    return params


def scene_request(args, opts):
    path = Path(args.scene).expanduser()
    check(
        path.is_file() and path.suffix.lower() == ".blend" and len(path.name) <= 140,
        "需要一个文件名不超过 140 字符的 .blend 文件",
    )
    check(0 < path.stat().st_size <= 32 * 1024**3, "场景为空或超过 32 GiB")
    return path, dict(render_params(args, opts), name=path.name)


def submit(path, params, url, *, queue):
    if not queue:
        nodes = request(url, "/v1/pool")["nodes"]
        check(
            any("blender" in n["kinds"] and n["gpu"] != "CPU" for n in nodes),
            "暂无在线 Windows GPU 渲染节点，请先确认渲染子电脑已上线。明确需要排队时可指定 --queue",
        )
    with path.open("rb") as stream:
        job = request(url, "/v1/jobs?" + urlencode(params), stream, timeout=600)
    show(job)
    return job["id"]


def jobs(args, opts):
    url = opts["url"]
    if args.command == "pool":
        return show(request(url, "/v1/pool"))
    if args.command == "jobs":
        return show(request(url, "/v1/jobs?limit=50"))
    if args.command == "render":
        check(args.dry_run or args.no_wait or args.output, "请提供 -o 场景结果.zip 或指定 --no-wait")
        check(not (args.no_wait and args.output), "--no-wait 时请在下载阶段指定输出路径")
        check(not (args.no_wait and args.extract_dir), "--no-wait 时请在 result 阶段指定 --extract-dir")
        path, params = scene_request(args, opts)
        if args.dry_run:
            return show(
                {
                    "dry_run": True,
                    "jobs": 1,
                    "scene": str(path.absolute()),
                    "bytes": path.stat().st_size,
                    "params": params,
                }
            )
        if args.output:
            destination(args.output, "zip")
        job_id = submit(path, params, url, queue=args.queue)
        if args.no_wait:
            return
    else:
        job_id = args.id
    check(re.fullmatch(r"[A-Za-z0-9_-]+", job_id), "无效任务 ID")
    path = "/v1/jobs/" + job_id
    if args.command == "cancel":
        return show(request(url, path, method="DELETE"))
    if args.command == "status":
        return show(request(url, path))
    target = destination(args.output, "zip")
    deadline = time.monotonic() + args.wait
    step = 1
    while True:
        job = request(url, path)
        state = job["status"]
        if state == "succeeded":
            receipt = request(url, path + "/result", timeout=600, save=download(target, job["result_bytes"]))
            if args.extract_dir:
                receipt.update(extract_frames(target, args.extract_dir))
            return show(dict(receipt, id=job_id, assigned_gpu=job.get("assigned_gpu")))
        check(state in ("queued", "running"), f"{job_id} {state} {job.get('error', '')}")
        remaining = deadline - time.monotonic()
        check(remaining > 0, f"{job_id} 仍在 {state}，请稍后用 result 下载，勿重复提交")
        time.sleep(min(step, remaining))
        step = min(step * 2, 4)


def voice_options(parser):
    for name, dest in (
        ("voice", "voice_id"),
        ("model", "model_id"),
        ("language", "language_code"),
        ("format", "output_format"),
    ):
        parser.add_argument("--" + name, dest=dest)
    for name in ("stability", "similarity-boost", "speed", "style"):
        parser.add_argument("--" + name, type=float)
    parser.add_argument("--speaker-boost", dest="use_speaker_boost", action=argparse.BooleanOptionalAction)


def main(argv=None):
    parser = argparse.ArgumentParser(description="漫哚内网工具")
    commands = parser.add_subparsers(dest="command", required=True)
    wizard = commands.add_parser("setup", help="设置或修改本机默认值")
    wizard.add_argument("--non-interactive", action="store_true")
    wizard.add_argument("--ask-urls", action="store_true", help="交互修改默认服务地址")
    wizard.add_argument("--tts-url")
    wizard.add_argument("--farm-url")
    voice_options(wizard)
    for name in ("voices", "models"):
        commands.add_parser(name).add_argument("--tts-url")
    commands.add_parser("doctor", help="检查内网连接，避免实际合成和渲染")
    speech = commands.add_parser("tts", help="生成配音")
    voice_options(speech)
    src = speech.add_mutually_exclusive_group(required=True)
    src.add_argument("--text")
    src.add_argument("--file")
    speech.add_argument("-o", "--output", required=True)
    speech.add_argument("--dry-run", action="store_true")
    commands.add_parser("pool", help="查看在线 GPU")
    commands.add_parser("jobs", help="最近任务")
    for name in ("status", "cancel", "result"):
        sub = commands.add_parser(name)
        sub.add_argument("id")
        if name == "result":
            sub.add_argument("-o", "--output", required=True)
            sub.add_argument("--extract-dir", help="下载 ZIP 后自动解压 PNG 序列到此目录")
            sub.add_argument("--wait", type=int, default=0)
    render = commands.add_parser(
        "render",
        help="一个 Blender 场景提交一次，返回一份 PNG 序列 ZIP",
        description="每次提交一个场景。默认连渲全部帧，保留相机切换，由主控分配节点。",
    )
    render.add_argument("scene", help="已打包的 .blend 主工程")
    render.add_argument("--dry-run", action="store_true", help="离线预览任务参数，不联网、不上传")
    render.add_argument("-o", "--output", help="输出 ZIP 路径（例 scene.zip）")
    render.add_argument("--extract-dir", help="下载 ZIP 后自动解压 PNG 序列到此目录")
    render.add_argument("--wait", type=int, default=3600)
    render.add_argument("--no-wait", action="store_true")
    render.add_argument("--queue", action="store_true")
    render.add_argument("--gpu", choices=GPU_CHOICES, help="由主控服务统一调度，无需指定")
    render.add_argument("--engine", choices=("cycles", "eevee", "workbench"))
    render.add_argument("--camera", help="明确指定固定机位时使用，默认沿用工程相机切换")
    render.add_argument("--frame", type=int, help="连渲起始帧（必须与 --frame-end 同时使用；省略则整镜头连渲）")
    render.add_argument("--frame-end", type=int, help="连渲结束帧（必须与 --frame 同时使用）")
    render.add_argument("--frame-step", type=int, help="连渲步长（1–100，默认 1）")
    for name in ("samples", "width", "height", "scale", "seed"):
        render.add_argument("--" + name, type=int)
    for name in ("denoise", "transparent"):
        render.add_argument("--" + name, action=argparse.BooleanOptionalAction)
    args = parser.parse_args(argv)
    if args.command == "setup":
        return setup(args)
    if args.command in ("voices", "models"):
        url = args.tts_url or (settings()["tts"]["url"] if CONFIG.is_file() else DEFAULT_TTS_URL)
        return show(request(url, "/api/" + args.command))
    if args.command == "doctor":
        return doctor(settings())
    if args.command == "tts":
        return speak(args, settings()["tts"])
    return jobs(args, render_settings())


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ERRORS as exc:
        sys.exit(f"操作失败 · {exc}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("已停止，已提交的任务可能仍在运行")
