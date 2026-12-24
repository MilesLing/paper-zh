"""Move PDF link rectangles together with the actual characters of each translated anchor."""

import re
from dataclasses import replace

import pymupdf as pdf


def annotations(page):
    d = page.parent
    kind, arr = d.xref_get_key(page.xref, "Annots")
    if kind == "xref":
        arr = d.xref_object(int(arr.split()[0]), compressed=True)
    if kind == "null":
        return "[]"
    if not arr.startswith("["):
        raise ValueError("需要检查页面批注结构")
    return arr


def text_under(raw, items, rect):
    chars = []
    for b, l in items:
        line = raw[b]["lines"][l]
        if not rect.intersects(pdf.Rect(line["bbox"])):
            continue
        for s in line["spans"]:
            for c in s["chars"]:
                box = pdf.Rect(c["bbox"])
                if pdf.Point((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2) in rect:
                    chars.append(c["c"])
    return "".join(chars).strip()


def pattern(token):
    fig = re.fullmatch(r"(?i)(fig(?:ure)?s?\.?|tab(?:le)?s?\.?)\s*([sS]?\d+[a-zA-Z]?)", token)
    if fig:
        return (
            ("图" if fig[1].lower().startswith("f") else "表")
            + r"\s*"
            + re.escape(fig[2])
            + r"(?!\d)"
        )
    if token.isdigit():
        return r"(?<!\d)" + token + r"(?!\d)"
    return re.escape(token)


def mark_inline(chars, raw, items, links, options, page_number, key):
    txt = "".join(ch.c for ch in chars)
    for a in links:
        ref = a["xref"]
        token = text_under(raw, items, a["from"])
        if not token:
            continue
        if not ref:
            raise ValueError("内联链接没有可用的对象编号，请单独适配")
        custom = options.get("anchors", {}).get(ref)
        if custom is not None:
            term, occ = custom if isinstance(custom, tuple) else (custom, 0)
            hits = list(re.finditer(re.escape(term), txt))[occ : occ + 1]
        else:
            hits = list(re.finditer(pattern(token), txt, re.IGNORECASE))
            if len(hits) > 1 and token.isdigit():
                # Restrict numbered references to bracketed contexts in case of ambiguous data.
                hits = [h for h in hits if re.search(r"[\[［][\d,，–\- ]*$", txt[: h.start()])]
        if len(hits) != 1 or any(ch.link for ch in chars[hits[0].start() : hits[0].end()]):
            raise ValueError(
                f"@{page_number} {key} 链接 {ref} 所指的 {token!r} 需在该块 anchors 中指定中文锚点和序号"
            )
        for j in range(*hits[0].span()):
            chars[j] = replace(chars[j], link=str(ref))


def relocate(page, arr, marks):
    doc = page.parent
    for key, rects in marks.items():
        if not key.isdecimal():
            continue
        src = int(key)
        for j, rect in enumerate(rects):
            ref = src
            if j:
                ref = doc.get_new_xref()
                doc.update_object(ref, doc.xref_object(src))
                for name in ("StructParent", "NM"):
                    doc.xref_set_key(ref, name, "null")
                arr = arr.rstrip()[:-1] + f" {ref} 0 R]"
            doc.xref_set_key(ref, "QuadPoints", "null")
            doc.xref_set_key(
                ref,
                "Rect",
                "[" + " ".join(f"{n:.4f}" for n in rect * ~page.transformation_matrix) + "]",
            )
    doc.xref_set_key(page.xref, "Annots", arr)
