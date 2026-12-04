"""web/compliance.js 合規對照表：結構、出處、措辭。沒有 node 時跳過。"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "需要 node 才能讀 web/compliance.js")
class TestCompliance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        code = f"console.log(JSON.stringify(require({json.dumps(str(ROOT / 'web' / 'compliance.js'))})))"
        cls.C = json.loads(subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True).stdout)
        cls.pages = set(re.findall(r'data-page="(\w+)"', (ROOT / "web" / "index.html").read_text(encoding="utf-8")))

    def test_rows_reference_sources_and_pages(self):
        self.assertGreaterEqual(len(self.C["ROWS"]), 10)
        for r in self.C["ROWS"]:
            self.assertIn(r["src"], self.C["SOURCES"])
            self.assertIn(r["level"], {"full", "partial", "none"})
            self.assertTrue(r["links"])
            for h, _ in r["links"]:
                self.assertIn(h.lstrip("#"), self.pages, h)

    def test_sources_are_official_titles_with_urls(self):
        s = self.C["SOURCES"]
        self.assertEqual(s["ai"]["title"], "金融業運用人工智慧(AI)指引")
        self.assertIn("代理 AI 安全諮詢文件", s["agent"]["title"])
        for v in s.values():
            self.assertTrue(v["url"].startswith("https://"))
            self.assertEqual(v["org"], "金融監督管理委員會")

    def test_wording_no_compliance_claims_or_real_bank(self):
        text = json.dumps(self.C, ensure_ascii=False)
        for bad in ("已符合", "完全符合", "已通過", "合規認證", "華南"):
            self.assertNotIn(bad, text)

    def test_ai_guideline_covers_six_chapters(self):
        refs = " ".join(r["ref"] for r in self.C["ROWS"] if r["src"] == "ai")
        for ch in ("第一章", "第二章", "第三章", "第四章", "第五章", "第六章"):
            self.assertIn(ch, refs)


if __name__ == "__main__":
    unittest.main()
