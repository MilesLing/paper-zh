"""Chinese paragraph composition inside the publication's column and figure geometry."""

import re
from bisect import bisect_left
from dataclasses import dataclass, field, replace
from itertools import accumulate, pairwise

import numpy as np
from fonts import ITALIC, ROMAN
from wordbreaks import word_interiors

START = "（［〔〈《「『【“‘"
END = "，。；：！？、）］〕〉》」』】”’"
CLOSE = END + "％%℃,.;:)]»°"
OPEN = START + "([«"
CJK_STOP = "，。、；："
FLOW = {"para", "brief", "summary", "cap"}
BLOCK = {"head", "title", "cell", "label", "list", "right", "highlight"}
# Family names include the embedded subset. The source may also contain CJK names.
BODY = "T430"


def han(x):
    return "\u3400" <= x <= "\u9fff" or "\uf900" <= x <= "\ufaff"


def latin(x):
    return (
        ord(x) < 0x024F or "\u0370" <= x <= "\u03ff" or x in "−×±–μ≤≥Δ′°"
    ) and x not in START + END


@dataclass
class Block:
    key: str
    src: str
    zh: str
    seq: list
    style: str
    left: float
    end: float
    indent: float
    fs: float
    rows: list
    regions: list
    opt: dict
    lines: list = field(default_factory=list)
    ys: list = field(default_factory=list)

    @property
    def width(self):
        return self.end - self.left


@dataclass
class Composed:
    x: float
    seq: list
    fs: float
    scale: float = 1.0
    trim: float = 0.0
    ratio: float = 0.0
    justified: bool = False
    forced: bool = False
    natural: float = 0.0
    stretch: float = 0.0

    @property
    def length(self):
        return (
            (sum(g.width + g.gap for g in self.seq) - self.seq[-1].gap - self.trim)
            * self.fs
            * self.scale
        )


def style_chars(b):
    face = b.opt.get("font")
    if not face:
        face = {
            "para": BODY,
            "summary": "S500",
            "brief": BODY,
            "title": "S700",
            "label": "S600",
            "head": "S650",
            "highlight": "S450",
            "list": "S400",
            "right": "S400",
            "cap": "S400",
            "cell": "S400",
        }.get(b.style, "S400")
    serif = face.startswith("T")
    use_roman = serif and ROMAN.exists() and ITALIC.exists()
    s = b.seq
    for i, item in enumerate(s):
        f = face
        italic = item.italic
        scale = item.scale
        shift = item.offset
        if use_roman and latin(item.c):
            f = "Italic" if italic else "Roman"
            italic = False
            scale *= 1.065
            if item.c.isupper() or item.c.isdigit():
                shift -= 0.01
        elif not serif and (item.c.isascii() or "\u0370" <= item.c <= "\u03ff"):
            scale *= 0.975
        if b.style == "cap" and b.opt.get("label_end", 0) > i:
            f = "S600"
        s[i] = replace(item, face=f, scale=scale, offset=shift, italic=italic)
    return s


def space_chars(s):
    for j, ch in enumerate(s[:-1]):
        c = ch.c
        d = s[j + 1].c
        gap = 0.0
        if c == " ":
            a = s[j - 1].c if j else ""
            if a in START or d in END:
                target = 0.02
            elif a in END:
                target = 0.025
            elif han(a) or han(d):
                target = 0.192
            else:
                target = 0.245
            gap = target - ch.width
        elif (
            not ch.script
            and not s[j + 1].script
            and (
                (han(c) and d.isascii() and d.isalnum()) or (han(d) and c.isascii() and c.isalnum())
            )
        ):
            gap = 0.165
        elif c in END and d in END + START:
            gap = -0.43
        elif c in END and s[j + 1].script == "@":
            gap = -0.41
        elif d in START and c not in OPEN:
            gap = -0.22
        elif c in END:
            gap = -0.15 if c in CJK_STOP else -0.2
        elif c in START and d in START:
            gap = -0.37
        elif ch.script == "@" and not s[j + 1].script and d not in CLOSE and d != " ":
            gap = 0.075
        elif ch.script == "_" and d not in END + START + " " and not s[j + 1].script:
            gap = 0.05
        s[j] = replace(ch, gap=gap)
    return s


def left_trim(s):
    if s in START:
        return 0.42
    return 0


def right_trim(s):
    if s in CJK_STOP:
        return 0.46
    if s in END:
        return 0.36
    return 0


def stretch_weight(a, b):
    if a.script and a.script == b.script:
        return 0
    if a.c == " ":
        return 1.65
    if b.c == " ":
        return 0
    if a.c in START or b.c in END:
        return 0.15
    if a.c in END or b.c in START:
        return 1.7
    if han(a.c) and han(b.c):
        return 1.0
    if han(a.c) or han(b.c):
        return 0.95
    if a.c in ",;/" or a.script and not b.script:
        return 0.45
    return 0.0


PROTECTED = re.compile(
    r"(?:图|表|数据|附录)\s*[Ss]?[0-9]+[A-Za-z]?(?:–[Ss]?[0-9]+[A-Za-z]?)?"
    r"|(?:[pPnNrR]\s*)?(?:<|>|[≤≥=])\s*[−+-]?\d+(?:\.\d+)?%?"
    r"|(?:\d+(?:[.,]\d+)*|\d+\s*[×x]\s*10)\s*(?:μg|mg|kg|cm|mm|μm|nm|mL|μL|mM|μM|ng|pg|kDa|℃|°C|min|[hs])(?:/mL|/kg)?(?![a-zA-Z])"
    r"|(?<![A-Za-z.])[A-Z]\.\s*[A-Z][a-z]{2,}"
    r"|(?:CD[48][+−]?|Treg|Th1|Th2|Th17|Tfh)\s*T?\s*细胞"
    r"|[TB]\s*细胞|第\s*\d+\s*[天周年组例次页]"
    r"|（[A-Z](?:[–、][A-Z])*）"
    r"|(?:^|[^\w])\d+[∶:]\d+(?:[∶:]\d+)?"
    r"|[一二三四五六七八九十\d]+\s*(?:名|例|个|种|份|倍|次|天|组|型|只|周)"
)


def boundaries(seq):
    txt = "".join(x.c for x in seq)
    protected = {i for m in PROTECTED.finditer(txt) for i in range(m.start() + 1, m.end())}
    interiors = word_interiors(txt)
    candidates = [0]
    penalties = {0: 0.0}
    for i in range(1, len(seq)):
        a, b = seq[i - 1], seq[i]
        l = a.c
        r = b.c
        if i in protected or r == " " or l in OPEN or r in CLOSE:
            continue
        if b.script and (not a.script or a.script == b.script):
            continue
        if l == " " and i > 1 and seq[i - 2].c in OPEN:
            continue
        if l in "×∶=≤≥" or r in "∶−–":
            continue
        penalty = 0
        if l == " ":
            penalty = 0.07
        elif a.script and not b.script:
            penalty = 0.3
        elif han(l) or han(r) or l in END or r in START:
            pass
        elif l in ",;":
            penalty = 0.05
        elif l == "/":
            penalty = 2
        elif l == "–":
            penalty = 3
        elif l == "-" and i > 2 and len(txt) > 15 and not b.script:
            penalty = 6
        elif l in "._" and a.link and a.link.startswith("http"):
            penalty = 4
        else:
            continue
        if l in CJK_STOP:
            penalty -= 0.08
        if r in "和及或与的":
            penalty += 0.18
        # Prefer a complete word to small changes in spacing. The penalty is
        # finite so that an unusually long phrase cannot force a bad line.
        if i in interiors and han(l) and han(r):
            penalty += 7.3
        candidates.append(i)
        penalties[i] = penalty
    candidates.append(len(seq))
    penalties[len(seq)] = 0.0
    return candidates, penalties


def compose_run(seq, em, indent):
    # A shortest path through legal line breaks, balancing every line of one paragraph.
    n = len(seq)
    stops, penalties = boundaries(seq)
    widths = list(accumulate((g.width + g.gap for g in seq), initial=0.0))
    weights = [stretch_weight(a, b) for a, b in pairwise(seq)] + [0.0]
    sums = list(accumulate(weights, initial=0.0))
    best = {0: (0.0, None)}
    for j in stops[1:]:
        end = j - 1 if seq[j - 1].c == " " else j
        if end < 1:
            continue
        opt = None
        for i in reversed(stops[: bisect_left(stops, j)]):
            if i >= end:
                continue
            first = indent if i == 0 else 0
            avail = em - first
            xtrim = left_trim(seq[i].c)
            ytrim = right_trim(seq[end - 1].c)
            used = widths[end] - widths[i] - seq[end - 1].gap - xtrim - ytrim
            delta = avail - used
            if delta < -max(2.4, 0.09 * em):
                break
            if i not in best:
                continue
            coefficient = sums[end - 1] - sums[i]
            terminal = j == n
            weight = 0.0
            stretch = 1.0
            if not terminal or delta < 0:
                # Avoid tracking inside Latin expressions. Apply tiny width changes only if
                # an unusually long unbreakable term leaves few legal CJK spacing points.
                weight = min(0.088, max(-0.043, delta / max(0.001, coefficient)))
                stretch = avail / (used + coefficient * weight)
                if not 0.938 <= stretch <= 1.069:
                    continue
            cost = 1.0 + (abs(weight) / (0.045 if weight >= 0 else 0.031)) ** 2.15
            cost += ((abs(stretch - 1)) / 0.015) ** 2.3 + penalties[j]
            if terminal and i:
                fraction = used / em
                if fraction < 0.25:
                    cost += ((0.25 - fraction) * 16) ** 2
                if fraction < 0.11:
                    cost += 15
            elif not terminal and used / em < 0.8:
                cost += 8
            total = best[i][0] + cost
            if opt is not None and opt[0] <= total:
                continue
            opt = (total, (i, end, first - xtrim, weight, stretch, ytrim, used, not terminal))
        if opt is not None:
            best[j] = opt
    if n not in best:
        return None
    path = []
    j = n
    while j:
        item = best[j][1]
        path.append(item)
        j = item[0]
    result = []
    for i, end, x, weight, scale, trim, natural, justify in reversed(path):
        row = list(seq[i:end])
        if weight:
            for k in range(len(row) - 1):
                row[k] = replace(row[k], gap=row[k].gap + weight * weights[i + k])
        result.append(
            Composed(
                x + left_trim(row[0].c) * (1 - scale),
                row,
                1,
                scale,
                trim,
                weight,
                justify,
                False,
                natural,
                scale - 1,
            )
        )
    return result


def direct(seq, style, em, indent):
    natural = sum(x.width + x.gap for x in seq) - seq[-1].gap
    ltrim = left_trim(seq[0].c)
    rtrim = right_trim(seq[-1].c)
    used = natural - ltrim - rtrim
    ratio = min(1, (em - indent) / used)
    if ratio < 0.943:
        return None
    at = em - used * ratio if style == "right" else indent
    return [Composed(at - ltrim * ratio, seq, 1, ratio, rtrim, natural=used)]


def break_text(b, fs):
    seq = b.seq
    chunks = []
    start = 0
    for k, g in enumerate(seq):
        if g.c == "|":
            chunks.append(seq[start:k])
            start = k + 1
    chunks.append(seq[start:])
    result = []
    for sub in chunks:
        while sub and sub[0].c == " ":
            sub = sub[1:]
        while sub and sub[-1].c == " ":
            sub = sub[:-1]
        if not sub:
            continue
        first = b.indent / fs if not result else 0
        em = b.width / fs
        lines = direct(sub, b.style, em, first) if b.style in BLOCK else None
        if not lines:
            lines = compose_run(sub, em, first)
        if not lines:
            return None
        for l in lines:
            l.fs = fs
            l.x = l.x * fs + b.left
            l.forced = len(chunks) > 1
        result.extend(lines)
    return result


def place(b):
    fs = b.fs
    for j in range(45):
        new = fs * (1 - 0.008 * j)
        lines = break_text(b, new)
        if lines and len(lines) <= len(b.rows):
            b.lines = lines
            break
    else:
        raise ValueError(f"{b.key} 区块无法容纳译文，请调整分栏或断句")
    n = len(b.lines)
    if n == 1:
        b.ys = [(b.rows[0] + b.rows[-1]) / 2 if b.style in ("head", "title", "cell") else b.rows[0]]
    elif b.style in FLOW:
        pitch = min((b.rows[-1] - b.rows[0]) / (n - 1), 1.64 * b.fs)
        b.ys = [b.rows[0] + pitch * j for j in range(n)]
    else:
        offset = 0.5 * (b.rows[-1] - b.rows[n - 1]) if b.style in ("head", "title") else 0
        b.ys = [t + offset for t in b.rows[:n]]
    if b.opt.get("dy"):
        b.ys = [t + b.opt["dy"] for t in b.ys]


def group_vertical(group):
    if len(group) < 2:
        return
    height = group[-1].rows[-1] - group[0].rows[0]
    fs = group[0].fs
    total = sum(len(b.lines) for b in group)
    if total < 2:
        return
    spacing = (
        0
        if group[0].style == "cap"
        else min(fs * 0.18, max(0, (height - fs * 1.35 * (total - 1)) / (len(group) - 1)))
    )
    pitch = (height - spacing * (len(group) - 1)) / (total - 1)
    pitch = min((1.7 if group[0].style == "cap" else 1.61) * fs, pitch)
    y = group[0].rows[0]
    for b in group:
        b.ys = [y + pitch * j for j in range(len(b.lines))]
        y = b.ys[-1] + pitch + spacing


def balance_column(group):
    """Smooth the leading within a fixed column. Keep each heading close to its source box."""
    lines = [(b, j) for b in group for j in range(len(b.lines))]
    if len(lines) < 2:
        return
    fs = next((b.fs for b in group if b.style == "para"), group[0].fs)
    y0 = group[0].rows[0] + group[0].opt.get("dy", 0.0)
    end = group[-1].rows[-1]
    defaults = []
    variance = []
    anchors = []
    bounds = []
    for i, ((prev, j), (b, k)) in enumerate(pairwise(lines)):
        if b is prev:
            rule = (1.28, 0.25, 1.19, 1.40) if b.style == "head" else (1.46, 1.0, 1.28, 1.68)
        elif b.style == "head":
            target = (b.rows[0] + b.rows[-1]) / 2 - (len(b.lines) - 1) * 0.63 * b.fs
            anchors.append((i, target - y0))
            rule = (2.24, 5.0, 1.82, 2.85)
        elif prev.style == "head":
            rule = (1.57, 1.2, 1.39, 1.84)
            if prev.opt.get("major"):
                rule = (1.96, 2.5, 1.55, 2.42)
        else:
            rule = (1.68, 2.0, 1.36, 2.14)
        nominal, flex, lo, hi = rule
        defaults.append(nominal * fs)
        variance.append(flex)
        bounds.append((lo * fs, hi * fs))
    # Penalize a shifted heading separately from an uneven baseline skip. The top
    # and bottom edges of the column have fixed positions, up to a safe line-height cap.
    mu = np.array(defaults)
    bound = np.array(bounds)
    n = len(mu)
    total = min(end - y0, bound[:, 1].sum())
    if total < bound[:, 0].sum():
        if total / n < 1.13 * fs:
            raise ValueError(f"原刊行距过密，请调整 {group[0].key} 的字号")
        bound[:, 0] = np.minimum(bound[:, 0], total / n * 0.99)
    stiffness = np.diag(1 / np.array(variance))
    # Keep the text leading regular even if one section translates more compactly.
    body = [
        idx for idx, ((a, j), (b, k)) in enumerate(pairwise(lines)) if a is b and b.style == "para"
    ]
    if body:
        stiffness[np.ix_(body, body)] += 2.2 * (np.eye(len(body)) - 1 / len(body))
    rhs = stiffness @ mu
    for idx, target in anchors:
        stiffness[: idx + 1, : idx + 1] += 1 / 56
        rhs[: idx + 1] += target / 56
    # Constrained least squares with an active set for individual height limits.
    free = list(range(n))
    sol = np.zeros(n)
    fixed = []
    while free:
        k = len(free)
        mat = np.ones((k + 1, k + 1))
        mat[-1, -1] = 0.0
        mat[:k, :k] = stiffness[np.ix_(free, free)]
        vec = rhs[free] - stiffness[np.ix_(free, fixed)] @ sol[fixed]
        sol[free] = np.linalg.solve(mat, np.append(vec, total - sol[fixed].sum()))[:k]
        off = np.maximum(sol[free] - bound[free, 1], bound[free, 0] - sol[free])
        if max(off) < 1.0e-6:
            break
        idx = free.pop(int(np.argmax(off)))
        fixed.append(idx)
        sol[idx] = min(bound[idx, 1], max(bound[idx, 0], sol[idx]))
    ys = [y0] + list(y0 + np.cumsum(sol))
    for (b, j), y in zip(lines, ys):
        b.ys[j] = float(y)


def layout_page(plan, adaptive):
    for b in plan:
        if b.style == "para" and b.indent > 4 and adaptive:
            b.indent = b.fs * 2
        place(b)
    if not adaptive:
        return
    # Only continuous original areas may be rebalanced. A new column, figure, rule,
    # footnote region, table or page always terminates a band.
    group = []
    category = None
    for b in plan + [None]:
        if b is None:
            kind = None
        else:
            kind = b.opt.get("band") or (b.style if b.style in ("para", "cap") else None)
        if group:
            prev = group[-1]
            if (
                kind != category
                or abs(b.left - prev.left) > 1.15
                or abs(b.end - prev.end) > 1.2
                or not 0 < b.rows[0] - prev.rows[-1] < 2.85 * b.fs
                or b.opt.get("separate")
            ):
                if category in ("main", "notes"):
                    balance_column(group)
                else:
                    group_vertical(group)
                group = []
        if kind:
            group.append(b)
            category = kind
