import importlib.util
import json
import sys

from layout import Path, pdf, records, typeset


def build(src, work, out):
    trans = records(work / "zh.txt")
    doc = pdf.open(src)
    log = []
    prof = work / "profile.py"
    if prof.exists():
        spec = importlib.util.spec_from_file_location("profile_local", prof)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        config = module.config
    else:
        config = lambda *a: {}
    typeset(doc, trans, config, log)
    if hasattr(config, "finish"):
        config.finish(doc, log)
    overlays = {}
    (work / "overlays.json").write_text(json.dumps(overlays, ensure_ascii=False, indent=1))
    doc.save(out, garbage=2, deflate=True, no_new_id=True)
    doc.close()
    (work / "layout.json").write_text(json.dumps(log, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
