"""Optional macOS word boundaries. They are hints, never requirements for fitting a line."""

import sys
from ctypes import CDLL, Structure, c_bool, c_char_p, c_long, c_uint, c_ulong, c_void_p
from functools import lru_cache


class CFRange(Structure):
    _fields_ = [("location", c_long), ("length", c_long)]


@lru_cache(maxsize=1)
def tokenizer():
    if sys.platform != "darwin":
        return None
    try:
        lib = CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

        def declare(name, result, *args):
            fn = getattr(lib, name)
            fn.restype = result
            fn.argtypes = args
            return fn

        def string(s):
            b = s.encode("utf8")
            return make_string(None, b, len(b), 0x08000100, False)

        release = declare("CFRelease", None, c_void_p)
        make_string = declare(
            "CFStringCreateWithBytes", c_void_p, c_void_p, c_char_p, c_long, c_uint, c_bool
        )
        locale = declare("CFLocaleCreate", c_void_p, c_void_p, c_void_p)
        create = declare(
            "CFStringTokenizerCreate", c_void_p, c_void_p, c_void_p, CFRange, c_ulong, c_void_p
        )
        advance = declare("CFStringTokenizerAdvanceToNextToken", c_ulong, c_void_p)
        current = declare("CFStringTokenizerGetCurrentTokenRange", CFRange, c_void_p)
    except (AttributeError, OSError):
        return None

    def interiors(s):
        # The tokenizer uses UTF-16 offsets. Substitute a single separator per
        # supplementary character in this analysis copy to keep Python indices aligned.
        sample = "".join(ch if ord(ch) <= 0xFFFF else " " for ch in s)
        region = string("zh_CN")
        zh = locale(None, region)
        text = string(sample)
        scanner = create(None, text, CFRange(0, len(sample)), 0, zh)
        try:
            out = set()
            while scanner and advance(scanner):
                span = current(scanner)
                out.update(range(span.location + 1, span.location + span.length))
            return out
        finally:
            for obj in (scanner, text, zh, region):
                if obj:
                    release(obj)

    return interiors


def word_interiors(text):
    scan = tokenizer()
    return scan(text) if scan and text else set()
