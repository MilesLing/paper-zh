"""Compare exact identifiers, percentages and statistical expressions within each translated block."""

import re
from collections import Counter

PATTERNS = {
    "数据库登录号": r"(?<![A-Za-z0-9])(?:GSE|GSM|CNP|SRR|ERR|PRJNA|PRJEB|CRA|E-MTAB-|PXD|NCT|PMID:?\s*)[0-9]{3,}",
    "货号或方案编号": r"(?:Cat\.?\s*#|货号|编号)\s*([A-Za-z0-9][A-Za-z0-9-]*)",
    "百分数": r"\d+(?:\.\d+)?\s*[%％]",
    "样本量标注": r"(?<![A-Za-z0-9])[nN]\s*=\s*\d+(?:,\d{3})*",
    "p 值与阈值": r"(?i)(?<![a-z0-9])p(?:[- ]value)?\s*([<>≤≥=]\s*(?:\d+\.\d+|\d+|\.\d+))",
    "核酸序列": r"[ATCG]{12,}",
}


def tokens(text, kind):
    s = (
        text.replace("-\n", "-")
        .replace("less than", "<")
        .replace("greater than", ">")
        .replace("％", "%")
    )
    if kind == "核酸序列":
        s = re.sub(r"\s+", "", s)
    return Counter(re.sub(r"\s+", "", x) for x in re.findall(PATTERNS[kind], s))


def audit(rows):
    errors = []
    counts = {}
    for kind in PATTERNS:
        total = 0
        for r in rows:
            en = tokens(r["en"], kind)
            zh = tokens(r["zh"], kind)
            total += sum(en.values())
            if en != zh:
                errors.append(
                    f"@{r['page']} {r['key']} {kind}需核对，源文独有 {dict(en - zh)}，译文独有 {dict(zh - en)}"
                )
        counts[kind] = total
    return counts, errors
