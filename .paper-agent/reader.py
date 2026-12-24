"""Local bilingual companion. Keep personal PDFs and searchable text entirely offline."""

import base64
import hashlib
import json
import os
import re
import tempfile
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

from layout import blocks, mainspan, pdf, targets


def page_image(page):
    scale = min(2.0, 1420 / max(page.rect.width, page.rect.height))
    pm = page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False)
    return base64.b64encode(pm.tobytes("jpeg", jpg_quality=88)).decode("ascii")


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def join_english(s, keep, links=()):
    # Undo physical line breaks inside a URL only when its full text is
    # corroborated by a link on this page. Preserve the printed protocol.
    if "\n" in s and "http" in s:
        for link in links:
            target = link.get("uri", "")
            if not target.startswith(("http://", "https://")):
                continue
            address = target.split("://", 1)[1]
            if address and address in s.replace("\n", ""):
                pattern = r"\n?".join(re.escape(c) for c in address)
                s = re.sub(pattern, lambda _: address, s)

    # Each paper may supply a reviewed list of genuine hyphens at physical line ends.
    def join(m):
        key = m[1] + "-" + m[2]
        return key if keep is None or key in keep else m[1] + m[2]

    s = re.sub(r"([A-Za-z0-9αβ]+)-\n([A-Za-z0-9αβ]+)", join, s)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s+([,.;:)\]])", r"\1", s)
    return s.replace("( ", "(").replace("naı¨ve", "naïve").replace("naı̈ve", "naïve")


def english_markup(source, key, keep, links=()):
    # Use the printed baseline, not the token's spelling, to distinguish exponents and subscripts.
    rows = []
    for b, j in targets(key, source):
        line = source[b]["lines"][j]
        main = mainspan(line)
        txt = ""
        for span in line["spans"]:
            text = span["text"]
            offset = (span["origin"][1] - main["origin"][1]) / main["size"]
            if (
                text.strip()
                and span["size"] <= main["size"] * 0.85
                and (offset <= -0.23 or offset >= 0.12)
            ):
                marker = "\ue001" if offset < 0 else "\ue002"
                txt = txt.rstrip() + marker + text + "\ue003"
            elif "Italic" in span["font"] and text.strip():
                txt += re.sub(r"\S+", lambda m: "\ue004" + m[0] + "\ue003", text)
            else:
                txt += text
        rows.append(txt.strip())
    raw = join_english("\n".join(rows), keep, links)
    raw = re.sub(r" +(?=[\ue001\ue002])", "", raw)
    raw = re.sub(r"(?<=\ue003) +(?=[,.;:)\]])", "", raw)
    raw = re.sub(r"(?<=\ue003) (?=s\b)", "", raw)
    plain = re.sub(r"[\ue001-\ue005]", "", raw)
    return plain, raw


def reader(job, base):
    meta = json.loads((job / "paper.json").read_text())
    archive = json.loads((job / "archive.json").read_text())
    stamp = json.loads((job / "build.json").read_text())
    orig = base / archive["original"]
    zh = base / archive["translation"]
    if not (
        digest(orig) == meta["sha256"] == archive["source"]
        and digest(zh) == stamp["preview"] == archive["sha256"]
        and digest(job / "layout.json") == stamp["layout"]
    ):
        raise ValueError("对照稿与归档 PDF 版本不一致")
    log = json.loads((job / "layout.json").read_text())
    rows = defaultdict(list)
    hyphens = job / "hyphens.txt"
    keep = set(hyphens.read_text().splitlines()) if hyphens.exists() else None
    # The archived EN file is a separate copy. The extraction hook for the
    # inbox PDF cannot supply text for pages drawn entirely as vector outlines.
    outlines_file = job / "outlines.json"
    outlines = {}
    if outlines_file.exists() or "outlines.json" in stamp.get("inputs", {}):
        if (
            not outlines_file.is_file()
            or digest(outlines_file) != stamp.get("inputs", {}).get("outlines.json")
        ):
            raise ValueError("轮廓页转录与排版版本不一致，请核对 outlines.json")
        outlines = json.loads(outlines_file.read_text())
    with pdf.open(orig) as d, pdf.open(zh) as z:
        for i, page in enumerate(d, 1):
            source = blocks(page) or outlines.get(str(i), [])
            links = page.get_links()
            for r in (v for v in log if v["page"] == i):
                en, markup = english_markup(source, r["key"], keep, links)
                # When a figure range spans columns in the journal, keep it together
                # in both halves of the reading aid if Chinese fitted it on one line.
                if rows[i] and rows[i][-1][0].endswith("–"):
                    continued = re.match(r"^(S?\d+[A-Z])\)[,.;]?", en)
                    if (
                        continued
                        and markup.startswith(continued[0])
                        and rows[i][-1][2].rstrip("），。；").endswith("–" + continued[1])
                    ):
                        rows[i][-1][0] += continued[0]
                        rows[i][-1][4] += continued[0]
                        en = en[continued.end() :].lstrip()
                        markup = markup[continued.end() :].lstrip()
                rows[i].append([en, r["zh"], r["plain"], r["style"], markup, r.get("reading_text")])
        pages = [
            {"a": page_image(p), "b": page_image(q), "rows": rows[i]}
            for i, (p, q) in enumerate(zip(d, z, strict=True), 1)
        ]
        title = meta.get("title_zh") or next(
            (r["plain"] for r in log if r["style"] == "title"), meta["title"]
        )
    payload = {
        "pages": pages,
        "journal": meta.get("journal") or meta["journal_abbr"],
        "year": meta["year"],
        "title": title,
        "enTitle": meta.get("title") or "",
        "orig": quote(os.path.relpath(orig, job)),
        "zh": quote(os.path.relpath(zh, job)),
        "cellpress": meta.get("format") == "cellpress",
        "count": len(log),
    }
    template = Path(__file__).with_name("reader.html").read_text()
    data = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        .replace("<", r"\u003c")
        .replace(">", r"\u003e")
        .replace("&", r"\u0026")
    )
    target = job / "对照阅读.html"
    with tempfile.TemporaryDirectory(dir=job, prefix=".reader-") as temp:
        staged = Path(temp) / target.name
        staged.write_text(template.replace("%%PAPER%%", data), encoding="utf-8")
        os.replace(staged, target)
    print(target)
    return target
