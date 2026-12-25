"""安装漫哚内网工具到当前用户的 Codex 技能目录。"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "skills" / "manduo-lan"
DEST = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex").expanduser() / "skills" / SOURCE.name
FILES = ("SKILL.md", "agents/openai.yaml", "scripts/manduo.py")


def install():
    if sys.version_info < (3, 9):  # noqa: UP036
        sys.exit("需要 Python 3.9 或更高版本")
    existing = DEST / "SKILL.md"
    if (
        DEST.exists()
        and any(DEST.iterdir())
        and (not existing.is_file() or "# 漫哚内网工具" not in existing.read_text(encoding="utf-8"))
    ):
        sys.exit(f"有其他同名目录，请先检查 {DEST}")
    args = sys.argv[1:]
    local = ROOT / "lan.local.json"
    config = Path.home() / ".config" / SOURCE.name / "config.json"
    defaults = (
        json.loads(local.read_text(encoding="utf-8")) if local.is_file() and not config.exists() else {}
    )
    for key in ("tts", "farm"):
        default = os.getenv(f"MANDUO_{key.upper()}_URL") or defaults.get(key)
        if default and "--" + key + "-url" not in args:
            args.extend(["--" + key + "-url", default])
    python = [sys.executable, "-X", "utf8"]
    status = subprocess.call([*python, str(SOURCE / FILES[-1]), "setup", *args])
    if status:
        sys.exit(status)
    if SOURCE.resolve() != DEST.resolve():
        for filename in FILES:
            target = DEST / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SOURCE / filename, target)
    print(f"已安装漫哚内网工具到 {DEST}。请在 Codex 中新开会话使用。", flush=True)
    status = subprocess.call([*python, str(DEST / FILES[-1]), "doctor"])
    if status:
        sys.exit("Skill 和配置已保存，部分检查失败。请检查网络或服务地址后重新运行 doctor。")


if __name__ == "__main__":
    install()
