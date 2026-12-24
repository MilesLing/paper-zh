"""Local lifecycle of a Codex paper translation. Translation is authored in the active conversation."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import unicodedata
from contextlib import ExitStack
from pathlib import Path

from build import build
from fonts import sources
from layout import ROOT, blocks, extract, pdf, read, records, targets
from reader import reader
from verify import verify

BASE = ROOT.parent
JOBS = ROOT / "jobs"
PDF_PREFIXES = {"original": "EN", "translation": "CN"}
LEGACY_NAMES = {"original": "原文.pdf", "translation": "中文版.pdf"}


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def discover():
    files = [f for f in BASE.iterdir() if f.suffix.lower() == ".pdf" and f.is_file()]
    for f in files:
        j = JOBS / sha(f)[:12]
        status = "待处理"
        label = f.name
        if (j / "archive.json").exists():
            info = json.loads((j / "archive.json").read_text())
            good = all(
                (BASE / info[k]).is_file() and sha(BASE / info[k]) == info[h]
                for k, h in (("original", "source"), ("translation", "sha256"))
            )
            status = "已归档" if good else "归档缺失或变动，需核对"
            if good:
                label = Path(info["original"]).parent.name
        elif (j / "paper.json").exists():
            status = "处理中"
        print(status, j.name, label)
    return files


def prepare(path):
    path = path.resolve()
    digest = sha(path)
    job = JOBS / digest[:12]
    job.mkdir(parents=True, exist_ok=True)
    if (job / "paper.json").exists():
        m = json.loads((job / "paper.json").read_text())
        if m["sha256"] != digest:
            raise ValueError("文件指纹前缀冲突")
        old = BASE / m["file"]
        if not old.exists() or sha(old) != digest:
            m["file"] = os.path.relpath(path, BASE)
            write(job / "paper.json", m)
        print("已有任务，保留译文", job)
        return
    with pdf.open(path) as d:
        if d.needs_pass:
            raise ValueError("需要未加密原件")
        text = "\n".join(extract(d))
        (job / "source.txt").write_text(text + "\n")
        (job / "zh.txt").touch(exist_ok=True)
        if not (job / "keep.json").exists():
            write(job / "keep.json", {})
        props = {
            "sha256": digest,
            "file": os.path.relpath(path, BASE),
            "pages": len(d),
            "title": d.metadata.get("title"),
            "subject": d.metadata.get("subject"),
            "year": "",
            "journal": "",
            "journal_abbr": "",
            "title_zh": "",
        }
        write(job / "paper.json", props)
        print(job, props)


def register_outlines(job,path):
    """Use manually transcribed outlines only for an otherwise textless source page."""
    import layout,verify
    fn=job / 'outlines.json'
    layout.blocks=verify.blocks=globals()['blocks']=_native_blocks
    if not fn.is_file():
        return
    entries=json.loads(fn.read_text())
    for rows in entries.values():
        for block in rows:
            for line in block["lines"]:
                line["dir"]=tuple(line["dir"])
    def with_outlines(page):
        rows=_native_blocks(page)
        if not rows and page.parent.name and Path(page.parent.name).resolve()==path.resolve():
            return entries.get(str(page.number+1),rows)
        return rows
    layout.blocks=verify.blocks=globals()['blocks']=with_outlines

_native_blocks=blocks

def load(key):
    if not re.fullmatch("[0-9a-f]{12}", key):
        raise ValueError("任务号应为源文件 SHA-256 的前 12 位")
    job = JOBS / key
    info = json.loads((job / "paper.json").read_text())
    path = BASE / info["file"]
    if (not path.exists() or sha(path) != info["sha256"]) and (job / "archive.json").exists():
        path = BASE / json.loads((job / "archive.json").read_text())["original"]
    if sha(path) != info["sha256"] or not info["sha256"].startswith(key):
        raise ValueError("文件指纹不匹配，请重新提取")
    register_outlines(job,path)
    return job, path, info


def pending(job, src):
    trans = records(job / "zh.txt")
    keep = json.loads((job / "keep.json").read_text())
    remaining = []
    n = 0
    with pdf.open(src) as d:
        if any(i < 1 or i > len(d) for i in trans) or any(
            i not in {str(j + 1) for j in range(len(d))} for i in keep
        ):
            raise ValueError("译文或保留区域页码越界")
        for i, p in enumerate(d, 1):
            B = blocks(p)
            seen = set()
            for key in trans.get(i, {}):
                cur = set(targets(key, B))
                if seen & cur:
                    raise ValueError(f"重复翻译 {i} {key}")
                seen.update(cur)
            n += len(seen)
            for k, v in keep.get(str(i), {}).items():
                if not v.strip():
                    raise ValueError("请说明保留原因")
                part = set(targets(k, B))
                if seen & part:
                    raise ValueError(f"原样保留区与其他区重叠 {i} {k}")
                seen.update(part)
            if not B:
                remaining.append(f"@{i} 无文本层，请单独检查扫描页")
            for j, b in enumerate(B):
                for a, l in enumerate(b["lines"]):
                    if (j, a) not in seen and read([l]).strip():
                        remaining.append(f"@{i} {j}.{a} " + read([l]))
    (job / "pending.txt").write_text("\n".join(remaining))
    print("已翻译源行", n, "待分类", len(remaining))
    if remaining:
        print("\n".join(remaining[:8]))
    return remaining


def name_part(meta, key):
    """Keep the actual title intact in metadata, changing only unsafe filename characters."""
    raw = meta.get(key)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"请填写 {key}")
    value = unicodedata.normalize("NFC", " ".join(raw.split()))
    if re.search(r"[\x00-\x1f\x7f]", value):
        raise ValueError(f"请检查 {key}")
    return value.translate(str.maketrans('/\\:*?"<>|', '／＼：＊？＂＜＞｜'))


def dirname(m):
    year = str(m.get("year", "")).strip()
    if not re.fullmatch(r"(19|20)[0-9]{2}", year):
        raise ValueError("请核对出版年")
    abbr = name_part(m, "journal_abbr")
    title = name_part(m, "title_zh")
    prefix = f"【{year}】【{abbr}】"

    # APFS counts UTF-16 code units. Most Unix filesystems count bytes.
    def size(s):
        if sys.platform == "darwin":
            return len(unicodedata.normalize("NFD", s).encode("utf-16-le")) // 2
        return len(os.fsencode(s))

    # Keep both PDF stems identical to the directory name after the language tag.
    limit = 255 - max(size(f"{tag}.pdf") for tag in PDF_PREFIXES.values())
    path_limit = os.pathconf(BASE, "PC_PATH_MAX") if hasattr(os, "pathconf") else -1

    def fits(name):
        # The title occurs twice in the full path. Allow one byte for the terminating NUL.
        if size(name) > limit:
            return False
        return path_limit < 0 or all(
            len(os.fsencode(path)) < path_limit for path in archive_paths(BASE / name).values()
        )

    if not fits(prefix + title):
        title = title[:limit]
        while title and not fits(prefix + title + "…"):
            title = title[:-1]
        if not title.strip():
            raise ValueError("归档路径过长，请核对文献库路径和期刊缩写 journal_abbr")
        title = title.rstrip() + "…"
    return prefix + title


def archive_paths(folder):
    return {key: folder / f"{tag}{folder.name}.pdf" for key, tag in PDF_PREFIXES.items()}


def generated(job):
    files = [
        *sources(),
        job / "zh.txt",
        job / "keep.json",
        job / "paper.json",
        job / "profile.py",
        job / "outlines.json",
        ROOT / "composition.py",
        ROOT / "wordbreaks.py",
        ROOT / "layout.py",
        ROOT / "anchors.py",
        ROOT / "fonts.py",
        ROOT / "build.py",
    ]
    return {p.name: sha(p) for p in files if p.is_file()}


def render(job, src):
    if not records(job / "zh.txt"):
        raise ValueError("需先在 zh.txt 中逐段撰写译文")
    if pending(job, src):
        raise ValueError("存在未处理源行，详见 pending.txt")
    out = job / "preview.pdf"
    build(src, job, out)
    write(
        job / "build.json",
        {
            "inputs": generated(job),
            "preview": sha(out),
            "layout": sha(job / "layout.json"),
            "overlays": sha(job / "overlays.json"),
        },
    )
    print("样张", out)


def check(job, src):
    out = job / "preview.pdf"
    stamp = json.loads((job / "build.json").read_text())
    if (
        stamp["inputs"] != generated(job)
        or sha(out) != stamp["preview"]
        or sha(job / "layout.json") != stamp.get("layout")
        or sha(job / "overlays.json") != stamp.get("overlays")
    ):
        raise ValueError("内容已更改，请重新 render")
    if pending(job, src):
        raise ValueError("存在未处理源行，详见 pending.txt")
    report = verify(src, out, job)
    write(job / "checks.json", report)
    print(report)
    if report["errors"]:
        raise ValueError("检查未通过，请修正后重试")


def publish(job, src, m):
    out = job / "preview.pdf"
    check(job, src)
    dest = BASE / dirname(m)
    if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
        raise ValueError("目标路径已占用")
    paths = archive_paths(dest)
    if (job / "archive.json").exists():
        archived = json.loads((job / "archive.json").read_text())
        if any(BASE / archived[key] != path for key, path in paths.items()):
            raise ValueError("已有归档，更新名称请使用 rename，避免重复归档")
    srcpath, zhpath = paths["original"], paths["translation"]
    if dest.exists() and any(dest.iterdir()):
        if not all(
            f.is_file() and not f.is_symlink() and sha(f) == sha(g)
            for f, g in [(srcpath, src), (zhpath, out)]
        ):
            raise ValueError("存在同名不同内容，保留原件。请核对题名和版本。")
        if (job / "archive.json").exists():
            print("已归档", dest)
            return
    else:
        with tempfile.TemporaryDirectory(dir=BASE, prefix=".publish-") as temp:
            tmp = Path(temp)
            for origin, name in ((src, srcpath.name), (out, zhpath.name)):
                shutil.copy2(origin, tmp / name)
                if sha(tmp / name) != sha(origin):
                    raise OSError("复制校验未通过")
            tmp.rename(dest)
    write(
        job / "archive.json",
        {
            "original": str(srcpath.relative_to(BASE)),
            "translation": str(zhpath.relative_to(BASE)),
            "sha256": sha(zhpath),
            "source": sha(src),
        },
    )
    print(dest)


def rename(job, src, m):
    """Migrate legacy filenames or change a title, preserving both PDFs and reader links."""
    index = job / "archive.json"
    old = json.loads(index.read_text())
    folder = Path(old["original"]).parent
    if folder.is_absolute() or len(folder.parts) != 1 or folder.name == "..":
        raise ValueError("归档路径越界")
    current = BASE / folder
    dest = BASE / dirname(m)
    if current.is_symlink() or not current.is_dir() or sha(src) != old["source"]:
        raise ValueError("归档目录或来稿不符")
    new = old.copy()
    prior = archive_paths(current)
    moves = []
    for key, target in archive_paths(dest).items():
        file = BASE / old[key]
        if file not in (current / LEGACY_NAMES[key], prior[key]):
            raise ValueError("归档文件名与记录不符，请先核对")
        digest = old["source" if key == "original" else "sha256"]
        if file.is_symlink() or not file.is_file() or sha(file) != digest:
            raise ValueError("归档文件有改动，请先核对并保留批注")
        local = current / target.name
        if local != file:
            moves.append((file, local))
        new[key] = str(target.relative_to(BASE))
    if dest != current:
        moves.append((current, dest))
    if not moves:
        print("名称已是最新", dest)
        return
    if any(target.is_symlink() or target.exists() for _, target in moves):
        raise ValueError("已有同名目录或文件，保留原归档")
    check(job, src)
    if sha(job / "preview.pdf") != old["sha256"]:
        raise ValueError("译本发生变化，请将内容修订与目录更名分开处理")
    with tempfile.TemporaryDirectory(dir=job, prefix=".rename-") as temp, ExitStack() as undo:
        stage = Path(temp)
        write(stage / "new.json", new)
        shutil.copy2(index, stage / "old.json")
        for origin, target in moves:
            if target.is_symlink() or target.exists():
                raise ValueError("已有同名目录或文件，保留原归档")
            origin.rename(target)
            undo.callback(target.rename, origin)
        os.replace(stage / "new.json", index)
        undo.callback(os.replace, stage / "old.json", index)
        if (job / "对照阅读.html").is_file():
            reader(job, BASE)
        undo.pop_all()
    print("已更名", dest)


def revise(job, src, m):
    """Replace only a verified, unmodified translation. Preserve every previous PDF."""
    check(job, src)
    index = job / "archive.json"
    archive = json.loads(index.read_text())
    dest = BASE / dirname(m)
    paths = archive_paths(dest)
    orig, current = paths["original"], paths["translation"]
    if (
        dest.is_symlink()
        or orig.is_symlink()
        or current.is_symlink()
        or orig != BASE / archive["original"]
        or current != BASE / archive["translation"]
        or sha(orig) != archive["source"]
        or sha(src) != archive["source"]
    ):
        raise ValueError("待修订的目录或来稿与归档记录不符")
    old_hash = archive["sha256"]
    if sha(current) != old_hash:
        raise ValueError("归档译本已由用户修改或批注，请另存修订版")
    out = job / "preview.pdf"
    new_hash = sha(out)
    if new_hash == old_hash:
        print("已是当前版本", current)
        return
    versions = job / "versions"
    versions.mkdir(exist_ok=True)
    backup = next(
        (
            p for p in versions.glob("v*/*.pdf")
            if (p.name == LEGACY_NAMES["translation"] or p.name.startswith(PDF_PREFIXES["translation"] + "【"))
            and not p.is_symlink() and p.is_file() and sha(p) == old_hash
        ),
        None,
    )
    if backup is None:
        seq = max((int(p.name[1:]) for p in versions.glob("v*") if p.name[1:].isdigit()), default=0)
        with tempfile.TemporaryDirectory(dir=versions, prefix=".save-") as tmp:
            folder = Path(tmp)
            shutil.copy2(current, folder / current.name)
            shutil.copy2(index, folder / index.name)
            if sha(folder / current.name) != old_hash:
                raise OSError("备份校验未通过")
            backup = folder.rename(versions / f"v{seq + 1}") / current.name
    archive.update(sha256=new_hash, previous=str(backup.relative_to(job)))
    with tempfile.TemporaryDirectory(dir=BASE, prefix=".revise-") as tmp:
        stage = Path(tmp)
        staged = stage / current.name
        shutil.copy2(out, staged)
        write(stage / index.name, archive)
        if sha(staged) != new_hash or sha(backup) != old_hash:
            raise OSError("版本校验未通过")
        if sha(current) != old_hash or sha(orig) != archive["source"]:
            raise ValueError("归档文件在检查期间发生变化，请保留并另存修订版")
        os.replace(staged, current)
        try:
            os.replace(stage / index.name, index)
        except OSError:
            if sha(current) == new_hash:
                shutil.copy2(backup, staged)
                os.replace(staged, current)
            raise
    print("已修订", current, "原版本", backup)


def main():
    parser = argparse.ArgumentParser(description="文献阅读 · 本地 PDF 译排与归档")
    sub = parser.add_subparsers(required=True, dest="cmd")
    sub.add_parser("list")
    a = sub.add_parser("prepare")
    a.add_argument("pdf", type=Path, nargs="?")
    for c in ("pending", "render", "check", "publish", "rename", "revise", "reader"):
        a = sub.add_parser(c)
        a.add_argument("job")
    args = parser.parse_args()
    if args.cmd == "list":
        discover()
        return
    if args.cmd == "prepare":
        for f in [args.pdf] if args.pdf else discover():
            prepare(f)
        return
    job, src, m = load(args.job)
    if args.cmd == "reader":
        reader(job, BASE)
    elif args.cmd == "publish":
        publish(job, src, m)
    elif args.cmd == "rename":
        rename(job, src, m)
    elif args.cmd == "revise":
        revise(job, src, m)
    else:
        {"render": render, "pending": pending, "check": check}[args.cmd](job, src)


if __name__ == "__main__":
    main()
