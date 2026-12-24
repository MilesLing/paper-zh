"""PDF translation typesetter. Coordinates use PDF points from the top left."""

import itertools
import re
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path

import pymupdf as pdf
from anchors import annotations, mark_inline, relocate
from composition import Block, layout_page, space_chars, style_chars
from fonts import get_font

ROOT = Path(__file__).resolve().parent
BLUE = 0x0097D1
RED = 0xAB4D4C


def blocks(p):
    return p.get_text("dict", flags=83)["blocks"]


def read(lines):
    return "\n".join("".join(s["text"] for s in l["spans"]).strip() for l in lines)


def extract(doc):
    for i, p in enumerate(doc, 1):
        yield f"@{i}"
        for b, bl in enumerate(blocks(p)):
            for j, l in enumerate(bl["lines"]):
                s = mainspan(l)
                yield f"{b}.{j} {s['origin'][0]:.1f},{s['origin'][1]:.1f} {s['size']:.1f} #{s['color']:06x} {read([l])}"


def targets(key, B):
    for k in key.split("+"):
        if not re.fullmatch(r"\d+(?:\.\d+(?:-\d+)?)?", k):
            raise ValueError("区块标记格式错误 " + k)
        b, _, a = k.partition(".")
        b = int(b)
        if b >= len(B):
            raise ValueError("区块不存在 " + k)
        ll = B[b]["lines"]
        if not a:
            yield from ((b, j) for j in range(len(ll)))
        else:
            st, _, end = a.partition("-")
            if not 0 <= int(st) <= int(end or st) < len(ll):
                raise ValueError("源行范围错误 " + k)
            yield from ((b, j) for j in range(int(st), int(end or st) + 1))


def mainspan(l):
    return max(l["spans"], key=lambda s: len(s["text"].strip()) * s["size"])


def records(src):
    data = defaultdict(dict)
    i = None
    for r in src.read_text().splitlines():
        if not r.strip() or r.startswith("#"):
            continue
        if r.startswith("@"):
            i = int(r[1:])
            continue
        if not i:
            raise ValueError("译文之前需有 @页码")
        key, t = r.split(" ", 1)
        if not t.strip() or key in data[i]:
            raise ValueError(f"译文为空或标记重复 @{i} {key}")
        data[i][key] = t
    return data


@dataclass(frozen=True)
class Char:
    c: str
    scale: float = 1
    offset: float = 0
    col: int = 0
    italic: bool = False
    link: str = ""
    weight: int = 400
    width: float = 0
    gap: float = 0
    face: str = ""
    script: str = ""


def rich(t, base, italics, cellpress=False, italic_occurrences=None):
    if cellpress:
        t = re.sub(r"(?<!/DC2)(?<=DC2)(pre-hm|hm)", r"_{\1}", t)
    t = t.replace("⁺", "^{+}").replace("⁻", "^{−}")
    if cellpress:
        t = re.sub(r"\[([0-9,–]+)\]", r"@{\1}", t)
    out = []
    for m in re.finditer(r"([@^_])\{([^}]+)\}|.", t):
        k, v = m.groups()
        if not k:
            out.append(replace(base, c=m[0]))
            continue
        b = replace(base, scale=0.72, offset=0.16 if k == "_" else -0.35, script=k)
        if k == "@":
            for z in re.finditer(r"\d+|.", v):
                link = (
                    "bib" + z[0]
                    if z[0].isdigit() and (not z.start() or v[z.start() - 1] != "–")
                    else ""
                )
                out.extend(replace(b, c=c, col=BLUE, link=link) for c in z[0])
        else:
            out.extend(replace(b, c=c) for c in v)
    raw = "".join(x.c for x in out)
    # Exponents must not turn e.g. IL7R + "int" into an unrelated token.
    baseline = "".join(x.c if not x.script else " " for x in out)
    selected = italic_occurrences or {}
    seen = defaultdict(int)
    for m in re.finditer(
        r"(?<![a-zA-Z0-9])[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*(?![a-zA-Z0-9])", baseline
    ):
        term = m[0]
        offset = 0 if term in italics else None
        if term in selected:
            if seen[term] >= len(selected[term]):
                raise ValueError(f"{term} 的正斜体出现次数与译文不符")
            offset = selected[term][seen[term]]
            seen[term] += 1
        if offset is not None:
            if not 0 <= offset < len(term):
                raise ValueError(f"{term} 的斜体偏移越界")
            for j in range(m.start() + offset, m.end()):
                out[j] = replace(out[j], italic=True)
    for term, info in selected.items():
        if seen[term] != len(info):
            raise ValueError(f"{term} 的正斜体出现次数与译文不符")
    if cellpress and base.col != RED:
        for m in re.finditer(r"补充信息|关键资源表|实验与研究参与者详情|详细方法|STAR★方法", raw):
            if base.weight == 700:
                continue
            dest = {
                "补充信息": "app1",
                "关键资源表": "sec8.1",
                "实验与研究参与者详情": "sec8.2",
                "详细方法": "sec8.3",
                "STAR★方法": "sec8",
            }[m[0]]
            if (dest == "app1" and raw.startswith("补充信息")) or (
                dest == "sec8.3" and not raw.startswith("详细方法")
            ):
                continue
            for j in range(*m.span()):
                out[j] = replace(out[j], col=BLUE, link=dest)
        for m in re.finditer(
            r"(?:图|表|数据) ?S?\d+[A-Z]?(?:(?:、| 和 |–|和|，)S?\d*[A-Z]?)*|https?://[a-zA-Z0-9/%#._?=~&:+\-]+|[a-zA-Z0-9.]+@[a-zA-Z0-9.]+",
            raw,
        ):
            val = m[0].rstrip("，、和– ")
            if val.startswith("http") or "@" in val:
                for j in range(len(val)):
                    out[m.start() + j] = replace(out[m.start() + j], col=BLUE, link=val)
                continue
            last = ""
            prev = 0
            for n in re.finditer(r"S?\d+[A-Z]?|[A-Z]", val):
                if n[0].startswith("S") or not val.startswith("图"):
                    last = "app1"
                elif n[0][0].isdigit():
                    last = "fig" + re.match(r"\d+", n[0])[0]
                for j in range(m.start() + prev, m.start() + n.end()):
                    out[j] = replace(out[j], col=BLUE, link=last)
                prev = n.end()
    return out


def reading_text(chars):
    """Share the PDF's actual italic, superscript, subscript, and citation runs."""

    def role(c):
        return c.script or ("i" if c.face == "Italic" or c.italic else "")

    markers = {"^": "\ue001", "_": "\ue002", "i": "\ue004", "@": "\ue005"}
    chunks = []
    for token, group in itertools.groupby(chars, key=role):
        content = "".join(c.c for c in group)
        chunks.append(markers[token] + content + "\ue003" if token else content)
    text = "".join(chunks)
    text = re.sub(r"([a-zA-Z0-9])\|(?=[\u4e00-\u9fff])", r"\1 ", text)
    text = re.sub(r"([\u4e00-\u9fff])\|(?=[a-zA-Z0-9])", r"\1 ", text)
    return text.replace("|", "")


class Fonts:
    def __init__(self, chars):
        self.buf = {name: get_font(name, chars[name]) for name in sorted(chars)}
        self.face = {w: pdf.Font(fontbuffer=b) for w, b in self.buf.items()}

        self.glyphs = {}

    def glyph(self, w, c):
        if (w, c) in self.glyphs:
            return self.glyphs[w, c]
        gid = self.face[w].has_glyph(ord(c))
        if not gid:
            raise ValueError("字体缺字 " + repr(c))
        # MuPDF truncates the embedded CID width table to thousandths of an em.
        self.glyphs[w, c] = (gid, int(self.face[w].glyph_advance(ord(c)) * 1000 + 0.0001) / 1000)
        return self.glyphs[w, c]

    def measure(self, chars):
        return [replace(x, width=self.glyph(x.face, x.c)[1] * x.scale) for x in chars]

    def paint(self, stream, x, y, line, size, height, links, scale=1.0):
        prev = None
        run = []
        a = x
        for j, c in enumerate(line):
            sig = (c.face, c.scale, c.offset, c.col, c.italic)
            if prev != sig:
                if run:
                    stream.append("[" + "".join(run) + "] TJ")
                run = []
                prev = sig
                r, g, b = pdf.sRGB_to_pdf(c.col)
                stream.append(
                    f"{r:.5f} {g:.5f} {b:.5f} rg /Zh{c.face} {size * c.scale:.5f} Tf {scale:.7f} 0 {0.19 if c.italic else 0} 1 {x:.4f} {height - y - c.offset * size:.4f} Tm"
                )
            glyph, _ = self.glyph(c.face, c.c)
            run.append(f"<{glyph:04x}>")
            if c.gap:
                run.append(f" {-1000 * c.gap / c.scale:.3f} ")
            if c.link:
                rect = pdf.Rect(
                    x,
                    y + (c.offset - 0.86 * c.scale) * size,
                    x + size * c.width * scale,
                    y + (c.offset + 0.2 * c.scale) * size,
                )
                arr = links[c.link]
                if j and line[j - 1].link == c.link:
                    arr[-1] |= rect
                else:
                    arr.append(rect)
            x += size * (c.width + c.gap) * scale
        if run:
            stream.append("[" + "".join(run) + "] TJ")
        return x - a - line[-1].gap * size * scale


def native_erase(p, spans):
    # Only for PDFlib streams with one absolute, untransformed text matrix per object.
    idx = defaultdict(list)
    for s in spans:
        x, y = s["origin"]
        idx[round(y * 10)].append((x - 0.12, s["bbox"][2] - 0.025, y))

    def drop(m):
        tm = re.findall(rb"([-0-9.]+) ([-0-9.]+) Tm", m[0])
        if len(tm) != 1:
            raise ValueError("源文排版不适用矩阵匹配模式")
        x, y = map(float, tm[0])
        y = p.rect.height - y
        if any(
            a <= x <= b and abs(y - c) < 0.25
            for i in range(round(y * 10) - 3, round(y * 10) + 4)
            for a, b, c in idx[i]
        ):
            return b""
        return m[0]

    data = re.sub(rb"\bBT\b.*?\bET\b", drop, p.read_contents(), flags=re.DOTALL)
    xref = p.parent.get_new_xref()
    p.parent.update_object(xref, "<<>>")
    p.parent.update_stream(xref, data)
    p.set_contents(xref)


def erase(p, spans):
    for s in spans:
        r = pdf.Rect(s["bbox"])
        r.y0 = r.y0 + 0.42 * r.height
        r.y1 = r.y0 + min(0.6, r.height)
        if not r.is_empty:
            p.add_redact_annot(r, fill=False, cross_out=False)
    p.apply_redactions(images=0, graphics=0, text=0)


def typeset(doc, trans, config, log):
    need = defaultdict(set)
    pages = []
    for i, edits in sorted(trans.items()):
        p = doc[i - 1]
        if p.rotation or p.cropbox_position != pdf.Point(0, 0):
            raise ValueError(f"第 {i} 页存在旋转或裁切偏移，请先适配坐标变换")
        B = blocks(p)
        changed = set()
        remove = []
        plan = []
        saved = None
        oldlinks = p.get_links()
        inline = oldlinks and not hasattr(config, "links")
        if inline:
            source_chars = p.get_text("rawdict", flags=83)["blocks"]
        if not getattr(config, "native", False) and any(
            a.type[0] == pdf.PDF_ANNOT_REDACT for a in p.annots()
        ):
            raise ValueError(f"第 {i} 页有未应用的涂黑批注，请保留并单独处理")
        if oldlinks:
            saved = annotations(p)
        for key, t in edits.items():
            ids = list(targets(key, B))
            if changed.intersection(ids):
                raise ValueError(f"重复指定 {i} {key}")
            changed.update(ids)
            L = [B[b]["lines"][j] for b, j in ids]
            orig = read(L)
            ss = [s for l in L for s in l["spans"]]
            if not all(l["dir"] == (1.0, 0.0) for l in L):
                raise ValueError(f"@{i} {key} 竖排或旋转文本须单独定位")
            m = mainspan(L[0])
            fs = m["size"]
            col = m["color"]
            rows = [mainspan(l)["origin"][1] for l in L]
            left = min(l["bbox"][0] for l in L)
            right = max(l["bbox"][2] for l in L)
            indent = L[0]["bbox"][0] - left
            sty = "head" if ("Bold" in m["font"] or "Heavy" in m["font"]) else "para"
            options = config(i, key, orig, ss, fs, left, right, sty)
            sty = options.get("style", sty)
            fs = options.get("size", fs)
            if options.get("bullet"):
                ss = [s for s in ss if s["text"] not in ["•", "○"] and s["text"].strip()]
                left = min(s["origin"][0] for s in ss)
                indent = 0
            remove.extend(ss)
            col = options.get("color", col)
            right = options.get("end", right)
            left = options.get("start", left)
            indent = options.get("indent", indent)
            bold = options.get("bold", sty in ("title", "head"))
            its = set(
                re.findall(
                    r"[a-zA-Z0-9-]+", " ".join(s["text"] for s in ss if "Italic" in s["font"])
                )
            )
            chars = rich(
                t,
                Char("", col=col, weight=700 if bold else 400),
                its,
                getattr(config, "cellpress", False),
                options.get("italic_occurrences"),
            )
            if inline:
                mark_inline(chars, source_chars, ids, oldlinks, options, i, key)
            if "baselines" in options:
                rows = options["baselines"]
            elif options.get("merge_baselines"):
                rows = [y for n,y in enumerate(rows) if n == 0 or abs(y-rows[n-1])>1]
            if not all(y > x + 1 for x, y in itertools.pairwise(rows)):
                raise ValueError(f"@{i} {key} 需按栏、行或单元格拆分")
            if sty == "cap" and (label := re.match(r"（[A-Z](?:[–、][A-Z])*）", t)):
                options["label_end"] = label.end()
            block = Block(
                key,
                orig,
                t,
                chars,
                sty,
                left,
                right,
                indent,
                fs,
                rows,
                [l["bbox"] for l in L],
                options,
            )
            for item in style_chars(block):
                need[item.face].add(item.c)
            plan.append(block)
        pages.append((i, plan, remove, inline, oldlinks, saved))
    fonts = Fonts(need)
    for i, plan, remove, inline, oldlinks, saved in pages:
        p = doc[i - 1]
        marks = defaultdict(list)
        stream = ["q BT 0 Tc 0 Tw 100 Tz 0 Ts 0 Tr"]
        for block in plan:
            block.seq = space_chars(fonts.measure(block.seq))
        try:
            layout_page(plan, getattr(config, "compose_groups", False))
        except Exception as ex:
            raise ValueError(f"第 {i} 页排版失败，{ex}") from ex
        for b in plan:
            placed = []
            stats = []
            for line, y in zip(b.lines, b.ys, strict=True):
                x = line.x
                fonts.paint(stream, x, y, line.seq, line.fs, p.rect.height, marks, line.scale)
                placed.append(
                    [
                        round(x, 3),
                        round(y, 3),
                        round(x + line.length, 3),
                        round(line.fs, 3),
                        "".join(c.c for c in line.seq),
                    ]
                )
                stats.append(
                    {
                        "justified": line.justified,
                        "tracking": round(line.ratio, 4),
                        "scale": round(line.scale, 5),
                        "trim": round(line.trim, 3),
                    }
                )
            if b.lines[0].fs < b.fs * 0.97:
                print("字号微调", i, b.key, round(b.lines[0].fs, 3), b.zh[:25])
            log.append(
                {
                    "page": i,
                    "key": b.key,
                    "en": b.src,
                    "zh": b.zh,
                    "plain": "".join(ch.c for ch in b.seq if ch.c != "|"),
                    "reading_text": reading_text(b.seq),
                    "lines": placed,
                    "style": b.style,
                    "regions": b.regions,
                    "metrics": stats,
                    "limits": [b.left, b.end],
                    "target": b.fs,
                }
            )
        if getattr(config, "native", False):
            native_erase(p, remove)
        else:
            erase(p, remove)
        if oldlinks and not getattr(config, "native", False):
            doc.xref_set_key(p.xref, "Annots", saved)
        if inline:
            relocate(p, saved, marks)
        if hasattr(config, "links"):
            config.links(p, oldlinks, marks, log)
        for weight, buf in fonts.buf.items():
            p.insert_font(fontname="Zh" + str(weight), fontbuffer=buf)
        stream.append("ET Q")
        ref = doc.get_new_xref()
        doc.update_object(ref, "<<>>")
        doc.update_stream(ref, ("\n" + "\n".join(stream) + "\n").encode())
        doc.xref_set_key(
            p.xref, "Contents", "[" + " ".join(f"{r} 0 R" for r in p.get_contents() + [ref]) + "]"
        )
