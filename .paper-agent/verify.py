import json
import re
from collections import Counter

import numpy as np
import pikepdf
from audit import audit
from layout import blocks, pdf, read, records, targets


def tidy(t):
    return re.sub(r"\s+", "", t)


def linkid(a):
    return (a.get("kind"), a.get("uri"), a.get("nameddest"), a.get("page"), str(a.get("to")))


def verify(src, dst, job):
    issues = []
    same = []
    pictures = 0
    refs = 0
    output_refs = 0
    citations = 0
    with pikepdf.Pdf.open(dst) as file:
        issues.extend(file.check_pdf_syntax())
    log = json.loads((job / "layout.json").read_text())
    trans = records(job / "zh.txt")
    keep = json.loads((job / "keep.json").read_text())
    if {(i, k): t for i, edits in trans.items() for k, t in edits.items()} != {
        (r["page"], r["key"]): r["zh"] for r in log
    }:
        issues.append("译文与排版区块不符")
    counts, errata = audit(log)
    issues.extend(errata)
    overlays = json.loads((job / "overlays.json").read_text())
    with pdf.open(src) as d, pdf.open(dst) as z, pdf.open(dst) as isolated:
        if len(d) != len(z):
            raise ValueError("页数变化")
        if [(r[0], r[2]) for r in d.get_toc()] != [(r[0], r[2]) for r in z.get_toc()]:
            issues.append("书签位置变化")
        if overlays:
            issues.append("图内原文应保持不变，不能有新增中文标注")
        if len(d.get_ocgs()) != len(z.get_ocgs()):
            issues.append("图层数量变化")
        figure_pages = []
        aligned = 0
        minimum = 100
        for i, (p, q) in enumerate(zip(d, z), 1):

            def err(s, i=i):
                issues.append(f"{i}: {s}")

            if (
                p.rect != q.rect
                or p.rotation != q.rotation
                or p.mediabox != q.mediabox
                or p.cropbox != q.cropbox
            ):
                err("尺寸或方向变化")
            rows = [a for a in log if a["page"] == i]
            orig = p.get_links()
            new = q.get_links()
            refs += len(orig)
            output_refs += len(new)
            if set(map(linkid, orig)) != set(map(linkid, new)):
                err("链接目标变化")
            if Counter(
                a.get("nameddest") for a in orig if a.get("nameddest", "").startswith("bib")
            ) != Counter(
                a.get("nameddest") for a in new if a.get("nameddest", "").startswith("bib")
            ):
                err("引文链接数变化")
            citations += sum(a.get("nameddest", "").startswith("bib") for a in orig)
            if any(not q.rect.intersects(a["from"]) for a in new):
                err("链接越界")
            pdf.TOOLS.store_shrink(100)
            ai = p.get_image_info(hashes=True)
            pdf.TOOLS.store_shrink(100)
            bi = q.get_image_info(hashes=True)
            if [(v["digest"], v["bbox"]) for v in ai] != [(v["digest"], v["bbox"]) for v in bi]:
                err("图像哈希或位置变化")
            # Render dense mosaics once per page at the same resolution.
            if ai:
                def pixels(pg):
                    pdf.TOOLS.store_shrink(100)
                    pm = pg.get_pixmap(matrix=pdf.Matrix(2, 2))
                    return np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width, pm.n)
                differs = np.any(pixels(p) != pixels(q), axis=2)
            for image in ai:
                box = pdf.Rect(image["bbox"]) & p.rect
                if box.is_empty:
                    continue
                # A page-sized scan can contain text to translate. Explicit figure
                # regions supplied for such a scan can be checked separately.
                if (
                    any(box.intersects(pdf.Rect(rect)) for row in rows for rect in row["regions"])
                    and box.get_area() > 0.90 * p.rect.get_area()
                ):
                    continue
                opts = {"matrix": pdf.Matrix(2, 2), "clip": box}
                if ai:
                    a0, b0, c0, e0 = (box * opts["matrix"]).irect
                    changed = differs[b0:e0, a0:c0].any()
                else:
                    changed = p.get_pixmap(**opts).digest != q.get_pixmap(**opts).digest
                if changed:
                    err("图片区域渲染有差异")
                else:
                    pictures += 1
                    if i not in figure_pages:
                        figure_pages.append(i)
            if not rows:
                if p.get_pixmap().digest != q.get_pixmap().digest:
                    err("保留页变化")
                else:
                    same.append(i)
                continue
            srcblocks = blocks(p)
            retain = {item for k in keep.get(str(i), {}) for item in targets(k, srcblocks)}
            before = "".join(read([srcblocks[b]["lines"][a]]) for b, a in sorted(retain))
            # Isolate the appended translation stream in a throwaway handle.
            # Articles often use the same Latin font in the original and translation.
            page = isolated[i - 1]
            refs_for_page = page.get_contents()
            isolated.xref_set_key(
                page.xref, "Contents", "[" + " ".join(f"{r} 0 R" for r in refs_for_page[:-1]) + "]"
            )
            page = isolated.reload_page(page)
            after = "".join(read(b["lines"]) for b in blocks(page))
            if re.sub(r"[\s•○]+", "", before) != re.sub(r"[\s•○]+", "", after):
                err("原文保留区有缺字或译区有残留")
            page.set_contents(refs_for_page[-1])
            page = isolated.reload_page(page)
            expected = "".join(l[4] for r in rows for l in r["lines"])
            visible = "".join(read(b["lines"]) for b in blocks(page))
            if tidy(visible) != tidy(expected):
                err("译文提取与排版记录不符")
            for r in rows:
                for met, line in zip(r["metrics"], r["lines"], strict=True):
                    if met["justified"]:
                        aligned += 1
                        if abs(line[2] - r["limits"][1]) > 0.025:
                            err("未达右栏界 " + r["key"])
            placed = []
            for r in rows:
                if tidy(r["plain"]) != tidy("".join(l[4] for l in r["lines"])):
                    err("文字未完整排入 " + r["key"])
                for x, y, right, fs, t in r["lines"]:
                    minimum = min(minimum, fs)
                    rect = pdf.Rect(x, y - fs * 0.83, right, y + fs * 0.12)
                    if not q.rect.contains(rect):
                        err("译文越界 " + r["key"])
                    if any(rect.intersects(other) for other in placed):
                        err("译文行相交 " + r["key"])
                    placed.append(rect)
            # White-area changes, line art damage and leftover characters are independently detectable.
            pdf.TOOLS.store_shrink(100)
            aa = p.get_pixmap(colorspace=pdf.csGRAY)
            pdf.TOOLS.store_shrink(100)
            bb = q.get_pixmap(colorspace=pdf.csGRAY)
            arr = lambda a: np.frombuffer(a.samples, dtype=np.uint8).reshape(a.height, a.width)
            mask = arr(aa) != arr(bb)
            for rect in [pdf.Rect(r) for row in rows for r in row["regions"]] + placed:
                a, b, c, e = rect.irect
                mask[max(0, b - 3) : e + 3, max(0, a - 3) : c + 3] = False
            if mask.any():
                err(f"译区外有 {mask.sum()} 个像素改变")
        return {
            "pages": len(z),
            "translated_blocks": len(log),
            "translated_figure_labels": sum(map(len, overlays.values())),
            "figure_pages": figure_pages,
            "fully_justified_lines": aligned,
            "tokens_checked": counts,
            "lines": sum(len(r["lines"]) for r in log),
            "unchanged_pages": same,
            "unchanged_image_regions_2x": pictures,
            "bookmarks": len(z.get_toc()),
            "source_links": refs,
            "translated_links": output_refs,
            "bibliographic_links": citations,
            "minimum_body_or_caption_pt": minimum,
            "errors": issues,
        }
