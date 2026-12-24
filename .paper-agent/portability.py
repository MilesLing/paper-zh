"""Register the local Codex skill, or back up the reusable tools without the library."""

import argparse
import os
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SKILL = "paper-zh"
# Allowlist individual files. Never walk the job, archive or virtual environment trees.
TOOLS = (
    "agent.py", "anchors.py", "audit.py", "build.py", "composition.py",
    "fonts.py", "layout.py", "portability.py", "reader.html", "reader.py",
    "requirements.txt", "test_agent.py", "verify.py", "wordbreaks.py",
    "NotoSansSC.ttf", "NotoSerifSC.ttf", "OFL.txt", "OFL-Serif.txt",
    f"skills/{SKILL}/SKILL.md", f"skills/{SKILL}/agents/openai.yaml",
)


def register():
    source = ROOT / "skills" / SKILL
    for file in (source / "SKILL.md", ROOT / "agent.py", ROOT.parent / "AGENTS.md"):
        if not file.is_file():
            raise FileNotFoundError(f"工程不完整，未找到 {file}")
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    entry = home / "skills" / SKILL
    if entry.is_symlink() and entry.resolve() == source:
        print("技能已注册", entry)
        return
    if entry.exists() or entry.is_symlink():
        raise FileExistsError(f"已存在同名技能或链接，未覆盖 {entry}")
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.symlink_to(source, target_is_directory=True)
    print("已注册文献阅读技能", entry)


def backup():
    base = ROOT.parent
    sources = [base / "AGENTS.md", *(ROOT / name for name in TOOLS)]
    for file in sources:
        if file.resolve() != file or not file.is_file():
            raise ValueError(f"工具文件缺失或指向其他位置，已停止打包 {file}")
    folder = ROOT / "backup"
    if folder.is_symlink():
        raise ValueError("请先核实备份目录的实际位置")
    folder.mkdir(exist_ok=True)
    output = folder / "文献阅读Agent.zip"
    if output.is_symlink():
        raise ValueError("已有同名链接，未覆盖")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        archive = Path(tmp) / output.name
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for file in sources:
                z.write(file, Path("文献阅读") / file.relative_to(base))
        with zipfile.ZipFile(archive) as z:
            if len(z.namelist()) != len(sources) or z.testzip() is not None:
                raise ValueError("压缩包完整性检查失败")
        os.replace(archive, output)
    print("已备份文献阅读工具", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="本地文献阅读工具的注册与备份")
    parser.add_argument("action", choices=["register", "backup"])
    args = parser.parse_args()
    try:
        {"register": register, "backup": backup}[args.action]()
    except (OSError, ValueError) as e:
        parser.error(str(e))
