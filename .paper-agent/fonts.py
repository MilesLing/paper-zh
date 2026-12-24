"""Build small embedded font subsets. Only the glyphs used in a paper are embedded."""

from io import BytesIO
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

BASE = Path(__file__).resolve().parent
MAC = Path("/System/Library/Fonts/Supplemental")
CJK = BASE / "NotoSerifSC.ttf"
SANS = BASE / "NotoSansSC.ttf"
ROMAN = MAC / "Times New Roman.ttf"
ITALIC = MAC / "Times New Roman Italic.ttf"


def sources():
    return [SANS, CJK] + [x for x in (ROMAN, ITALIC) if x.exists()]


def subset_font(path, chars, weight=None, index=0):
    chars = set(chars) - set("\r\n\t")
    font = TTFont(path, fontNumber=index, recalcTimestamp=False, lazy=True)
    cmap = font.getBestCmap()
    absent = chars - set(map(chr, cmap))
    if absent:
        raise ValueError(f"{path.name} 缺字 {''.join(sorted(absent))}")
    if font["OS/2"].fsType & 0x302:
        raise ValueError(f"{path.name} 不允许子集嵌入")
    settings = subset.Options(layout_features=[], hinting=False)
    settings.drop_tables += [
        "DSIG",
        "BASE",
        "vhea",
        "vmtx",
        "GPOS",
        "GSUB",
        "JSTF",
        "GDEF",
        "FFTM",
        "morx",
        "mort",
        "kern",
        "hdmx",
        "VDMX",
    ]
    ss = subset.Subsetter(options=settings)
    ss.populate(text="".join(sorted(chars)))
    ss.subset(font)
    if weight is not None and "fvar" in font:
        instantiateVariableFont(font, {"wght": weight}, inplace=True)
        # Variable fonts may retain the name of their lightest master for every
        # instance. Use distinct names so that readers cache each weight separately.
        family = "Noto Serif SC" if path == CJK else "Noto Sans SC"
        style = {400: "Regular", 500: "Medium", 600: "SemiBold", 700: "Bold"}.get(
            weight, f"W{weight}"
        )
        names = {
            1: family if weight in (400, 700) else family + " " + style,
            2: "Bold" if weight == 700 else "Regular",
            4: family + " " + style,
            6: family.replace(" ", "") + "-" + style,
            16: family,
            17: style,
        }
        for rec in font["name"].names:
            if rec.nameID in names:
                rec.string = names[rec.nameID].encode(rec.getEncoding())
    out = BytesIO()
    font.save(out)
    font.close()
    return out.getvalue()


def get_font(family, chars):
    if family[0] in ("S", "T") and family[1:].isdigit():
        return subset_font(SANS if family.startswith("S") else CJK, chars, int(family[1:]))
    if family == "Roman":
        return subset_font(ROMAN, chars)
    if family == "Italic":
        return subset_font(ITALIC, chars)
    raise ValueError(family)
