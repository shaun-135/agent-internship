"""web/report.html 監理報表：檔案完整、無新相依、措辭。全部為合成資料。"""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "web"
NODE = shutil.which("node")


class TestReport(unittest.TestCase):
    def test_scripts_are_local_and_exist(self):
        html = (WEB / "report.html").read_text(encoding="utf-8")
        srcs = re.findall(r'<script src="([^"]+)"', html)
        self.assertEqual(srcs, ["data.js", "sha256.js", "report.js"])
        for s in srcs:
            self.assertTrue((WEB / s).exists() or s == "data.js", s)
        self.assertNotIn("http://", html.replace("https://", ""))  # 沒有外部 CDN
        self.assertIn("@media print", html)

    def test_disclaimer_and_bank_name(self):
        js = (WEB / "report.js").read_text(encoding="utf-8")
        self.assertIn("示範銀行", js)
        self.assertIn("合成資料", js)
        self.assertNotIn("華南", js)
        for bad in ("已符合", "已通過"):
            self.assertNotIn(bad, js)

    def test_dashboard_has_export_button(self):
        self.assertIn("data-report", (WEB / "app.js").read_text(encoding="utf-8"))

    def test_profile_page_wired(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-page="profile"', html)
        self.assertIn('id="page-profile"', html)
        self.assertIn("renderProfile", (WEB / "app.js").read_text(encoding="utf-8"))

    @unittest.skipUnless(NODE, "需要 node")
    def test_report_js_syntax(self):
        subprocess.run([NODE, "--check", str(WEB / "report.js")], check=True)


if __name__ == "__main__":
    unittest.main()
