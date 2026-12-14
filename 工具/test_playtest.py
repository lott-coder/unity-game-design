import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from playtest import report

HEADER = "项目,场景,机制,来源,版本,参与号,尝试号,使用,结果,秒\n"
FIRST = "驮春记,首战,绕位回春,真人,A,p1,1,1,成功,30\n"


class PlaytestTests(unittest.TestCase):
    def test_retries_failures_and_median(self):
        rows = (FIRST + "驮春记,首战,绕位回春,真人,A,p1,2,1,成功,40\n"
                "驮春记,首战,绕位回春,真人,A,p2,1,0,失败,18\n"
                "驮春记,首战,绕位回春,真人,A,p1,3,1,失败,14\n")
        text = report(io.StringIO(HEADER + rows))
        self.assertIn("曾使用的参与号 1/2（50.0%），使用次数 3/4（75.0%）", text)
        self.assertIn("成功率 2/3（66.7%），成功耗时中位数 35.00 秒", text)
        self.assertIn("未使用　1 个参与号，成功率 0/1（0.0%）", text)
        self.assertIn("无成功记录", text)
        self.assertIn("参与号不足 5 个", text)

    def test_no_pooling_between_groups(self):
        rows = [FIRST] + [FIRST.replace(old, new) for old, new in (
            ("驮春记", "另一项目"), ("首战", "次战"), ("绕位回春", "短闪"),
            ("真人", "模拟"), ("真人", "模拟加速"), ("真人", "真人加速"),
            ("真人", "模拟/补血"), (",A,", ",B,"))]
        text = report(io.StringIO(HEADER + "".join(rows)))
        self.assertEqual(text.count("成功率 1/1"), len(rows))
        self.assertEqual(text.count("无样本"), len(rows))

    def test_reject_duplicate_even_when_result_changes(self):
        for row in (FIRST, FIRST.replace("成功", "失败")):
            with self.assertRaisesRegex(ValueError, "第 3 行与第 2 行.*重复"):
                report(io.StringIO(HEADER + FIRST + row))

    def test_reject_bad_rows_with_location(self):
        for row in ["缺列", FIRST.rstrip() + ",多列", '"未闭合', FIRST.replace("真人", "未知"),
                    FIRST.replace("p1", " "), FIRST.replace(",1,成功", ",2,成功"),
                    FIRST.replace("成功", "待定")] + [
                        FIRST.replace("30", s) for s in ("0", "-5", "NaN", "inf", "三十")]:
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "第 2 行"):
                report(io.StringIO(HEADER + row))

    def test_reject_header_or_no_samples(self):
        for body in ("", HEADER, HEADER.replace("来源", "场景")):
            with self.assertRaises(ValueError):
                report(io.StringIO(body))

    def test_cli_reads_bom_and_rejects_partial_results(self):
        with tempfile.TemporaryDirectory() as folder:
            csv = Path(folder) / "试玩.csv"
            for data, expected in [(HEADER + FIRST, 0), (HEADER + FIRST + "缺列", 2)]:
                original = data.encode("utf-8-sig")
                csv.write_bytes(original)
                run = subprocess.run(
                    [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).with_name("playtest.py")), str(csv)],
                    capture_output=True, encoding="utf-8")
                self.assertEqual(run.returncode, expected, run.stderr)
                self.assertEqual(csv.read_bytes(), original)
                self.assertEqual([csv], list(csv.parent.iterdir()))
                if expected:
                    self.assertEqual(run.stdout, "")
                    self.assertIn("第 3 行", run.stderr)
                else:
                    self.assertIn("绕位回春", run.stdout)
