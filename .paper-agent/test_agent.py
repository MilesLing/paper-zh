"""Smoke tests for a newly received paper using a temporary, synthetic PDF."""

import io
import json
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import quote
from zipfile import ZipFile

import agent
import portability
from composition import Block, boundaries, break_text, space_chars
from layout import Char, pdf, reading_text, rich
from reader import join_english


class PaperTest(unittest.TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name).resolve()
        change = patch.multiple(agent, BASE=self.root, JOBS=self.root / "jobs")
        change.start()
        self.addCleanup(change.stop)
        self.src = self.root / "new test.PDF"
        with pdf.open() as d:
            p = d.new_page(width=400, height=420)
            p.insert_text((26, 35), "Example Journal 2024", fontsize=12)
            p.insert_text(
                (26, 87), "An association across two study sites", fontname="hebo", fontsize=15
            )
            p.insert_text(
                (26, 132),
                "The response was associated with a lower score (n = 42) [1].",
                fontsize=10,
            )
            p.insert_text((26, 170), "The data do not establish causality (Figure 1).", fontsize=10)
            p.insert_link(
                {
                    "kind": pdf.LINK_URI,
                    "from": pdf.Rect(26, 20, 150, 38),
                    "uri": "https://example.org",
                }
            )
            p.insert_link(
                {
                    "kind": pdf.LINK_URI,
                    "from": p.search_for("[1]")[0],
                    "uri": "https://example.org/ref/1",
                }
            )
            p.insert_link(
                {
                    "kind": pdf.LINK_URI,
                    "from": p.search_for("Figure 1")[0],
                    "uri": "https://example.org/fig1",
                }
            )
            p.draw_line((26, 52), (361, 52), color=(0.2, 0.5, 0.2))
            pm = pdf.Pixmap(pdf.csRGB, (0, 0, 36, 30), False)
            pm.clear_with(165)
            p.insert_image(pdf.Rect(100, 222, 280, 372), pixmap=pm)
            p = d.new_page(width=400, height=420)
            p.insert_text((26, 64), "[1] Example Journal. 2024. 1:1-10.", fontsize=10)
            d.set_toc([[1, "Results", 1], [1, "References", 2]])
            d.save(self.src)
        self.sha = agent.sha(self.src)
        self.key = self.sha[:12]
        agent.prepare(self.src)
        self.job, src, self.meta = agent.load(self.key)
        self.assertEqual(self.src, src)
        self.meta.update(
            year=2024, journal="Example Journal", journal_abbr="Ex J", title_zh="两个研究中心观察到的关联"
        )
        agent.write(self.job / "paper.json", self.meta)
        agent.write(self.job / "keep.json", {"1": {"0": "刊名和年份"}, "2": {"0": "参考文献"}})
        self.zh = self.job / "zh.txt"
        self.zh.write_text(
            "@1\n1 两个研究中心观察到的关联\n2 该应答与较低的评分相关（n = 42）[1]。\n3 现有数据无法确立因果关系（图 1）。\n"
        )

    def test_full_cycle(self):
        agent.prepare(self.src)
        self.assertIn("因果", self.zh.read_text())
        self.assertEqual(agent.discover(), [self.src])
        self.assertEqual(agent.pending(self.job, self.src), [])
        agent.render(self.job, self.src)
        agent.publish(self.job, self.src, self.meta)
        d = self.root / "【2024】【Ex J】两个研究中心观察到的关联"
        en, cn = d / f"EN{d.name}.pdf", d / f"CN{d.name}.pdf"
        self.assertEqual(set(d.iterdir()), {en, cn})
        self.assertEqual(agent.sha(en), self.sha)
        with pdf.open(cn) as pdfdoc:
            t = pdfdoc[0].get_text()
            self.assertIn("Example Journal 2024", t)
            self.assertIn("两个研究中心", t)
            self.assertIn("[1]", t)
            self.assertNotIn("associated", t)
            self.assertEqual(len(pdfdoc.get_toc()), 2)
            self.assertEqual(len(pdfdoc[0].get_links()), 3)
            # Mixed Chinese and Latin fonts can yield multiple boxes for one phrase.
            hits = pdfdoc[0].search_for("图 1")
            self.assertTrue(hits)
            target = pdf.Rect()
            for rect in hits:
                target |= rect
            fig = next(a for a in pdfdoc[0].get_links() if a["uri"].endswith("fig1"))
            self.assertGreater((fig["from"] & target).get_area() / fig["from"].get_area(), 0.85)
            for hit in hits:
                self.assertTrue(fig["from"].contains((hit.tl + hit.br) * 0.5))
            area = pdfdoc[0].search_for("[1]")[0]
            anchor = next(a for a in pdfdoc[0].get_links() if a["uri"].endswith("/ref/1"))
            self.assertGreater((anchor["from"] & area).get_area() / anchor["from"].get_area(), 0.85)
        companion = agent.reader(self.job, self.root)
        self.assertTrue(companion.is_file())
        self.assertNotIn("%%PAPER%%", companion.read_text())
        # Re-running with identical inputs must be safe.
        agent.render(self.job, self.src)
        agent.publish(self.job, self.src, self.meta)
        self.src.unlink()
        self.assertEqual(agent.load(self.key)[1], en)
        cn.write_bytes(b"locally annotated file")
        with self.assertRaisesRegex(ValueError, "存在同名"):
            agent.publish(*agent.load(self.key))
        self.assertEqual(cn.read_bytes(), b"locally annotated file")

    def test_reader_outline_pages(self):
        # Simulate an archived source with no native text on its first page.
        with pdf.open(self.src) as d:
            page_blocks = agent.blocks(d[0])
        transcript = self.job / "outlines.json"
        agent.write(transcript, {"1": page_blocks})
        agent.render(self.job, self.src)
        agent.publish(self.job, self.src, self.meta)
        with patch("reader.blocks", return_value=[]):
            html = agent.reader(self.job, self.root)
        self.assertIn("An association across two study sites", html.read_text())
        self.assertIn("两个研究中心观察到的关联", html.read_text())
        before = html.read_bytes()
        agent.write(transcript, {})
        with self.assertRaisesRegex(ValueError, "outlines.json"):
            agent.reader(self.job, self.root)
        self.assertEqual(html.read_bytes(), before)

    def test_reader_wrapped_url(self):
        links = [{"uri": "http://example.org/data/a-01"}]
        text = "See https://example.org/\ndata/a-\n01.\nNext sentence."
        self.assertEqual(
            join_english(text, set(), links),
            "See https://example.org/data/a-01. Next sentence.",
        )
        self.assertEqual(
            join_english("See https://example.org/\nFollow up.", None, links),
            "See https://example.org/ Follow up.",
        )

    def test_script_fonts(self):
        chars = rich(
            "IL7R^{int}CCR7^{int}，CD123^{high} 与 CD123^{low}",
            Char(""),
            {"IL7R", "CCR7", "CD123"},
            True,
            {"CD123": (None, 0)},
        )
        self.assertEqual("".join(c.c for c in chars if c.italic), "IL7RCCR7CD123")
        self.assertEqual("".join(c.c for c in chars if c.script), "intinthighlow")
        self.assertEqual(reading_text(chars).count("\ue004"), 3)
        with self.assertRaisesRegex(ValueError, "出现次数"):
            rich("CD123", Char(""), set(), True, {"CD123": (None, 0)})

    def test_missing_link(self):
        self.zh.write_text(self.zh.read_text().replace("[1]", ""))
        with self.assertRaisesRegex(ValueError, "锚点"):
            agent.render(self.job, self.src)

    def test_revision(self):
        agent.render(self.job, self.src)
        agent.publish(self.job, self.src, self.meta)
        folder = self.root / agent.dirname(self.meta)
        dest = folder / f"CN{folder.name}.pdf"
        initial = agent.sha(dest)
        self.zh.write_text(self.zh.read_text().replace("现有数据", "这些数据"))
        agent.render(self.job, self.src)
        with self.assertRaisesRegex(ValueError, "同名"):
            agent.publish(self.job, self.src, self.meta)
        agent.revise(*agent.load(self.key))
        self.assertNotEqual(agent.sha(dest), initial)
        self.assertEqual(agent.sha(folder / f"EN{folder.name}.pdf"), self.sha)
        self.assertEqual(agent.sha(self.job / "versions/v1" / dest.name), initial)
        self.assertEqual(
            agent.sha(dest), json.loads((self.job / "archive.json").read_text())["sha256"]
        )
        agent.revise(*agent.load(self.key))
        self.assertFalse((self.job / "versions/v2").exists())
        # A local edit must survive even when the revision command is used explicitly.
        dest.write_bytes(b"local annotations")
        with self.assertRaisesRegex(ValueError, "批注"):
            agent.revise(*agent.load(self.key))
        self.assertEqual(dest.read_bytes(), b"local annotations")

    def test_composition(self):
        sample = "两组之间的结果比较（图 1A）显示，观察到的差异存在不确定性。每组均包括三名参与者，样本量较小。"
        seq = space_chars([Char(c, width=1.0 if not c.isascii() else 0.5) for c in sample])
        choices, _ = boundaries(seq)
        for term in ("图 1A", "三名"):
            start = sample.index(term)
            for i in range(start + 1, start + len(term)):
                self.assertNotIn(i, choices)
        b = Block("0", "", sample, seq, "para", 50, 215, 20, 10, [10, 24, 38, 52], [], {})
        lines = break_text(b, b.fs)
        self.assertGreater(len(lines), 1)
        self.assertEqual(lines[0].x, 70)
        for line in lines[:-1]:
            self.assertTrue(line.justified)
            self.assertAlmostEqual(line.x + line.length, b.end, places=5)
            self.assertNotIn(line.seq[-1].c, "（《“")
            self.assertNotIn(line.seq[0].c, "！？，。、）”")
        self.assertFalse(lines[-1].justified)
        self.assertLess(lines[-1].x + lines[-1].length, b.end)
        self.assertEqual("".join(g.c for row in lines for g in row.seq), sample)

    def test_changed_number(self):
        self.zh.write_text(self.zh.read_text().replace("42", "24"))
        agent.render(self.job, self.src)
        with self.assertRaisesRegex(ValueError, "未通过"):
            agent.check(self.job, self.src)

    def test_incomplete(self):
        self.zh.write_text("@1\n1 标题\n")
        self.assertEqual(len(agent.pending(self.job, self.src)), 2)
        with self.assertRaisesRegex(ValueError, "未处理"):
            agent.render(self.job, self.src)
        self.zh.write_text("@1\n1 标题\n1.0 重复\n")
        with self.assertRaisesRegex(ValueError, "重复翻译"):
            agent.pending(self.job, self.src)
        self.zh.write_text("@1\n1.1-2 越界\n")
        with self.assertRaisesRegex(ValueError, "范围错误"):
            agent.pending(self.job, self.src)

    def test_input_change(self):
        agent.render(self.job, self.src)
        self.zh.write_text(self.zh.read_text().replace("数据", "资料"))
        with self.assertRaisesRegex(ValueError, "更改"):
            agent.publish(self.job, self.src, self.meta)
        self.src.write_bytes(b"changed after preparation")
        with self.assertRaisesRegex(ValueError, "指纹"):
            agent.load(self.key)

    def test_archive_name(self):
        meta = dict(year=2026, journal_abbr="Nature", title_zh="三阴性乳腺癌对化疗应答的生态型")
        self.assertEqual(agent.dirname(meta), "【2026】【Nature】三阴性乳腺癌对化疗应答的生态型")
        meta.update(journal_abbr=" J  Exp Med ", title_zh="T/B 细胞:\n一项研究")
        self.assertEqual(agent.dirname(meta), "【2026】【J Exp Med】T／B 细胞： 一项研究")
        self.assertEqual(meta["title_zh"], "T/B 细胞:\n一项研究")
        for field in ("year", "journal_abbr", "title_zh"):
            with self.assertRaises(ValueError):
                agent.dirname({**meta, field: ""})
        with self.assertRaisesRegex(ValueError, "出版年"):
            agent.dirname({**meta, "year": "2026-02"})
        long_name = agent.dirname({**meta, "title_zh": "免疫" * 300})
        self.assertTrue(long_name.endswith("…"))
        long_dir = self.root / long_name
        long_dir.mkdir()
        for tag in ("EN", "CN"):
            (long_dir / f"{tag}{long_name}.pdf").touch()

    def test_legacy_filenames(self):
        agent.render(self.job, self.src)
        agent.publish(*agent.load(self.key))
        folder = self.root / agent.dirname(self.meta)
        en, cn = folder / f"EN{folder.name}.pdf", folder / f"CN{folder.name}.pdf"
        index = self.job / "archive.json"
        expected = json.loads(index.read_text())
        legacy = expected.copy()
        old_en, old_cn = folder / "原文.pdf", folder / "中文版.pdf"
        for key, file, old in (("original", en, old_en), ("translation", cn, old_cn)):
            file.rename(old)
            legacy[key] = str(old.relative_to(self.root))
        agent.write(index, legacy)
        companion = agent.reader(self.job, self.root)
        before = companion.read_bytes()
        # The archived copy is sufficient even if the inbox was already cleared.
        self.src.unlink()
        with self.assertRaisesRegex(ValueError, "rename"):
            agent.publish(*agent.load(self.key))
        cn.write_bytes(b"another paper")
        with self.assertRaisesRegex(ValueError, "同名"):
            agent.rename(*agent.load(self.key))
        self.assertEqual(cn.read_bytes(), b"another paper")
        cn.unlink()
        with patch.object(agent, "reader", side_effect=OSError("模拟中断")), self.assertRaises(OSError):
            agent.rename(*agent.load(self.key))
        self.assertEqual(set(folder.iterdir()), {old_en, old_cn})
        self.assertEqual(json.loads(index.read_text()), legacy)
        self.assertEqual(companion.read_bytes(), before)
        agent.rename(*agent.load(self.key))
        agent.rename(*agent.load(self.key))
        self.assertEqual(set(folder.iterdir()), {en, cn})
        self.assertEqual(json.loads(index.read_text()), expected)
        self.assertEqual(agent.sha(en), self.sha)
        self.assertEqual(agent.sha(cn), expected["sha256"])
        self.assertEqual(agent.load(self.key)[1], en)
        for file in (en, cn):
            self.assertIn(quote(file.name), companion.read_text())
        for file in (old_en, old_cn):
            self.assertNotIn(quote(file.name), companion.read_text())
        agent.publish(*agent.load(self.key))
        agent.revise(*agent.load(self.key))

    def test_rename(self):
        agent.render(self.job, self.src)
        agent.publish(self.job, self.src, self.meta)
        old = self.root / agent.dirname(self.meta)
        companion = agent.reader(self.job, self.root)
        before = companion.read_bytes()
        zh_hash = agent.sha(old / f"CN{old.name}.pdf")
        self.meta.update(journal_abbr="Ex J Med")
        dest = self.root / agent.dirname(self.meta)
        agent.write(self.job / "paper.json", self.meta)
        agent.render(self.job, self.src)
        with self.assertRaisesRegex(ValueError, "重复归档"):
            agent.publish(*agent.load(self.key))
        dest.mkdir()
        with self.assertRaisesRegex(ValueError, "同名"):
            agent.rename(*agent.load(self.key))
        dest.rmdir()
        with patch.object(agent, "reader", side_effect=OSError("模拟中断")), self.assertRaises(OSError):
            agent.rename(*agent.load(self.key))
        self.assertTrue(old.is_dir())
        self.assertFalse(dest.exists())
        self.assertEqual(companion.read_bytes(), before)
        self.assertTrue(json.loads((self.job / "archive.json").read_text())["original"].startswith(old.name))
        agent.rename(*agent.load(self.key))
        agent.rename(*agent.load(self.key))
        self.assertFalse(old.exists())
        en, cn = dest / f"EN{dest.name}.pdf", dest / f"CN{dest.name}.pdf"
        self.assertEqual(set(dest.iterdir()), {en, cn})
        self.assertEqual(agent.sha(en), self.sha)
        self.assertEqual(agent.sha(cn), zh_hash)
        self.assertIn(quote(dest.name), companion.read_text())
        self.assertNotIn(quote(old.name), companion.read_text())
        self.src.unlink()
        self.assertEqual(agent.load(self.key)[1], en)
        agent.revise(*agent.load(self.key))
        cn.write_bytes(b"local comments")
        with self.assertRaisesRegex(ValueError, "批注"):
            agent.rename(*agent.load(self.key))
        self.assertEqual(cn.read_bytes(), b"local comments")


class PortabilityTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.tools = self.base / "文献阅读" / ".paper-agent"
        self.home = self.base / "codex"
        self.entry = self.home / "skills" / "paper-zh"
        for change in (
            patch.object(portability, "ROOT", self.tools),
            patch.dict(os.environ, {"CODEX_HOME": str(self.home)}),
        ):
            change.start()
            self.addCleanup(change.stop)
        for name in portability.TOOLS:
            file = self.tools / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(name)
        (self.tools.parent / "AGENTS.md").write_text("文献阅读")

    def test_registration(self):
        portability.register()
        portability.register()
        self.assertTrue(self.entry.is_symlink())
        self.assertEqual(self.entry.resolve(), self.tools / "skills" / "paper-zh")
        self.entry.unlink()
        self.entry.mkdir()
        other = self.entry / "SKILL.md"
        other.write_text("已有技能")
        with self.assertRaises(FileExistsError):
            portability.register()
        self.assertEqual(other.read_text(), "已有技能")

    def test_tools_only_backup(self):
        (self.tools.parent / "原文.pdf").write_bytes(b"private")
        (self.tools / "jobs").mkdir()
        (self.tools / "jobs" / "zh.txt").write_text("private")
        (self.tools / "notes.py").write_text("private")
        portability.backup()
        archive = self.tools / "backup" / "文献阅读Agent.zip"
        with ZipFile(archive) as z:
            expected = {"文献阅读/AGENTS.md"} | {
                f"文献阅读/.paper-agent/{name}" for name in portability.TOOLS
            }
            self.assertEqual(set(z.namelist()), expected)
            self.assertIsNone(z.testzip())
            self.assertNotIn(b"private", b"".join(z.read(name) for name in z.namelist()))
        # A replaced tool must not cause personal material to enter the next backup.
        digest = agent.sha(archive)
        template = self.tools / "reader.html"
        template.unlink()
        template.symlink_to(self.tools / "jobs" / "zh.txt")
        with self.assertRaises(ValueError):
            portability.backup()
        self.assertEqual(agent.sha(archive), digest)


if __name__ == "__main__":
    with redirect_stdout(io.StringIO()):
        unittest.main(verbosity=2)
