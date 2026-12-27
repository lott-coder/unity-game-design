import io
import os
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import check_docs
import lookup


class Workspace(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class LookupTests(Workspace):
    def setUp(self):
        super().setUp()
        self.spec = self.write("spec/春/战斗.md", "# 规则\n## R1 反馈\n命中\n### 打断\n结束\n## R10 追击\n靠墙")
        self.write("项目/春/项目卡.md", "# 春\n## 当前状态\n待定")
        self.write("spec/秋/战斗.md", "# 另一项目\n命中")
        self.write("change/春/历史.md", "命中")
        self.write("knowledge/春/对照.md", "# 连续弹反\n## 动作\n片盘")
        self.write("项目/春/迭代/首轮/提案.md", "命中")
        self.write("项目/春/迭代/首轮/Builds/输出.md", "命中")

    def test_direct_read_includes_children_and_original_file_hash(self):
        raw = b"\xef\xbb\xbf" + self.spec.read_text(encoding="utf-8").replace("\n", "\r\n").encode()
        self.spec.write_bytes(raw)
        part = lookup.read(self.root, self.spec, "R1")
        self.assertIn("#L2-L5", part)
        self.assertIn(lookup.sha(raw), part)
        self.assertIn("打断", part)
        self.assertNotIn("追击", part)
        self.assertTrue(lookup.read(self.root, self.spec, "L3").endswith("\n命中"))
        self.assertTrue(lookup.read(self.root, self.spec, "L3-L4").endswith("命中\n### 打断"))

    def test_invalid_range_ambiguous_title_and_fences(self):
        lines = ["~~~", "## R1 样例", "~~~", "## R1 当前"]
        self.assertEqual(lookup.section(lines, "R1"), (4, 4))
        for part in ("R2", "L0", "L5", "L3-L1", "R1"):
            with self.subTest(part=part), self.assertRaises(ValueError):
                lookup.section(lines + (["## R1 重复"] if part == "R1" else []), part)

    def test_scope_default_and_explicit(self):
        def search(**options):
            return lookup.find(self.root, "春", ["命中"], **options)
        self.assertEqual(len(search()), 1)
        self.assertIn("spec/春/", search()[0])
        self.assertIn("change/春/", search(area="change")[0])
        self.assertEqual(len(search(iteration="首轮")), 1)
        self.assertIn("首轮/提案.md", search(iteration="首轮")[0])
        self.assertTrue(lookup.find(self.root, "春", ["连续", "片盘"], area="knowledge"))
        self.assertFalse(lookup.find(self.root, "春", ["命中", "靠墙"]))
        self.assertFalse((self.root / ".vector-index").exists())

    def test_design_declaration_is_current_local_and_switches_cached_scope(self):
        card = "项目/春/项目卡.md"
        mark = "沿用 [现行设计 · GDD 0.2](迭代/GDD-0.2/README.md)。"
        self.write("项目/春/迭代/GDD-0.2/README.md", "# 现行")
        self.write("项目/春/迭代/GDD-0.2/分册/关卡.md", "## 失火井\n命中")
        self.write("项目/春/迭代/首轮/README.md", "# 旧版")
        self.write(card, f"## 当前状态\n{mark}续接[首轮](迭代/首轮/README.md)。\n"
                         "~~~\n沿用 [现行设计 · 错误](../越界)。\n~~~\n## 历史\n"
                         "沿用 [现行设计 · 旧版](迭代/首轮/README.md)。")
        hits = lookup.find(self.root, "春", ["命中"], index=True)
        self.assertEqual(len(hits), 2)
        self.assertTrue(any("GDD-0.2/分册/关卡.md#L1-L2" in h for h in hits))
        self.assertFalse(lookup.find(self.root, "春", ["失火井"], area="knowledge"))
        self.assertFalse(lookup.find(self.root, "春", ["失火井"], iteration="首轮"))
        self.write(card, "## 当前状态\n沿用 [现行设计 · 旧版](迭代/首轮/README.md)。")
        self.assertFalse(lookup.find(self.root, "春", ["失火井"], index=True))
        cache, = (self.root / ".vector-index").rglob("*.json")
        self.assertNotIn("GDD-0.2", cache.read_text(encoding="utf-8"))

    def test_design_rejects_invalid_or_multiple_declarations(self):
        mark = "沿用 [现行设计 · 甲](迭代/首轮/README.md)。"
        self.write("项目/春/迭代/首轮/README.md", "甲")
        self.write("项目/秋/迭代/首轮/README.md", "乙")
        for line in (mark.replace("首轮", "../../秋/迭代/首轮"), mark.replace("首轮", "缺失"),
                     mark.replace("README.md", "提案.md"), mark + "\n" + mark, mark + mark):
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "现行设计"):
                self.write("项目/春/项目卡.md", "## 当前状态\n" + line)
                lookup.find(self.root, "春", ["命中"])

    def test_relevance_and_excerpt_prefer_visible_text_to_link_addresses(self):
        self.write("spec/春/链接.md", "## [一](书.md#减速)\n## 二\n[减速](书.md)\n"
                   "## 三\n[例](书.md#减速)\n[来源](旧版.md)后实际减速\n## 减速时机\n看动作")
        hits = lookup.find(self.root, "春", ["减速"])
        self.assertEqual([h.split("  ")[1].split()[0] for h in hits], ["L7", "L6", "L3", "L1"])
        self.assertIn("来源后实际减速", hits[1])
        self.assertNotIn("旧版.md", hits[1])
        self.assertIn("仅链接地址命中", hits[-1])
        self.assertIn("书.md#减速", hits[-1])
        self.assertEqual(hits, lookup.find(self.root, "春", ["减速"], index=True))

    def test_multiword_visible_match_beats_title_with_address_only_term(self):
        self.write("spec/春/提示.md", "## 锁定\n[旧例](示例.md#瞄准)\n"
                   "## 操作\n锁定后可瞄准\n## 瞄准\n### 中断\n退出锁定")
        hits = lookup.find(self.root, "春", ["锁定", "瞄准"])
        self.assertEqual(len(hits), 3)
        self.assertIn("锁定后可瞄准", hits[0])
        self.assertIn("退出锁定", hits[1])
        self.assertIn("部分词仅在链接地址中", hits[2])

    def test_workbench_finds_only_local_unity_skill_entries(self):
        self.write("AGENTS.md", "常驻约定")
        self.write(".agents/skills/unrelated/SKILL.md", "技能范围")
        self.write(".agents/skills/unity-design/references/例子.md", "技能范围")
        expected = set()
        for name in ("unity-briefs", "unity-design", "unity-research"):
            path = f".agents/skills/{name}/SKILL.md"
            self.write(path, f"# {name}\n技能范围")
            expected.add(path)
            hits = lookup.find(self.root, "工作台", ["技能范围"], index=True)
            self.assertEqual({hit.split("#")[0] for hit in hits}, expected)
        self.assertEqual(hits, lookup.find(self.root, "工作台", ["技能范围"]))
        self.assertFalse(lookup.find(self.root, "春", ["技能范围"]))
        self.assertFalse(lookup.find(self.root, "工作台", ["技能范围"], area="knowledge"))

    def test_boundaries_and_limit(self):
        for project in ("../春", "春/迭代", "春\\迭代", "..", "", "*", "D:"):
            with self.subTest(project=project), self.assertRaises(ValueError):
                lookup.find(self.root, project, ["命中"])
        with self.assertRaises(ValueError):
            lookup.read(self.root, "../外部.md", "L1")
        with self.assertRaises(ValueError):
            lookup.find(self.root, "春", ["命中"], iteration="../旧版")
        self.assertEqual(len(lookup.find(self.root, "春", ["R"], limit=1)), 1)

    def test_incremental_reuse_same_size_same_timestamp_add_remove(self):
        def indexed():
            return lookup.find(self.root, "春", ["命中"], index=True)
        self.assertEqual(indexed(), lookup.find(self.root, "春", ["命中"]))
        cache, = (self.root / ".vector-index").rglob("*.json")
        self.assertNotIn("命中", cache.read_text(encoding="utf-8"))
        with patch.object(lookup, "headings", wraps=lookup.headings) as parse:
            self.assertTrue(indexed())
            parse.assert_not_called()
            stat = self.spec.stat()
            self.spec.write_text(self.spec.read_text(encoding="utf-8").replace("反馈", "受击"), encoding="utf-8")
            os.utime(self.spec, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            self.assertIn("受击", indexed()[0])
            self.assertEqual(parse.call_count, 1)
            self.spec.unlink()
            self.write("spec/春/新页.md", "命中")
            self.assertIn("新页", indexed()[0])
            self.assertEqual(parse.call_count, 2)
            self.assertNotIn("战斗", cache.read_text(encoding="utf-8"))
        lookup.find(self.root, "春", ["命中"], area="change", index=True)
        lookup.find(self.root, "秋", ["命中"], index=True)
        self.assertEqual(len(list(cache.parent.glob("*.json"))), 3)

    def test_invalid_cache_and_write_error_use_source(self):
        def indexed():
            return lookup.find(self.root, "春", ["命中"], index=True)
        hits = indexed()
        cache, = (self.root / ".vector-index").rglob("*.json")
        cache.write_text(cache.read_text(encoding="utf-8").replace("反馈", "错误"), encoding="utf-8")
        with redirect_stderr(io.StringIO()) as messages:
            self.assertEqual(indexed(), hits)
            self.assertIn("无法校验", messages.getvalue())
            cache.write_bytes(b"{")
            with patch.object(lookup.os, "replace", side_effect=OSError("不可写")):
                self.assertEqual(indexed(), hits)
            self.assertIn("未能同步", messages.getvalue())
            self.assertEqual(list(cache.parent.iterdir()), [cache])


class NavigationTests(Workspace):
    def setUp(self):
        super().setUp()
        self.write("README.md", "# 工作区\n[原文](规范/规则.md#标题)\n[外部](D:/不存在)\n"
                   "[并列](../另一个工作区/文档.md)\n~~~\n[示例](无.md)\n~~~")
        self.write("AGENTS.md", "范围")
        self.write("规范/规则.md", "# 标题\n[战斗 R1](../spec/春/战斗.md)")
        self.write("项目/README.md", "[春](春/项目卡.md) [R1](../change/春/交付.md)")
        self.write("项目/春/项目卡.md", "# 春\n## 当前状态\n[R1](../../change/春/交付.md)")
        self.write("change/README.md", "[交付](春/交付.md)")
        self.write("change/春/交付.md", "交付")
        self.write("spec/README.md", "[春](春/战斗.md)")
        self.write("spec/春/战斗.md", "# 战斗\n[交付](../../change/春/交付.md)\n## R1 规则")
        self.write("knowledge/README.md", "[经验](春/经验.md#L1-L2)")
        self.write("knowledge/春/经验.md", "# 经验\n一种情况")

    def test_local_only_and_read_only(self):
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(check_docs.check(self.root)[:2], ([], []))
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_missing_design_is_advisory_but_bad_declaration_is_an_error(self):
        (self.root / "spec/春/战斗.md").unlink()
        self.write("规范/规则.md", "# 标题")
        self.write("spec/README.md", "# 现行规格")
        errors, notes, _ = check_docs.check(self.root)
        self.assertFalse(errors)
        self.assertTrue(any("检索范围" in n for n in notes))
        self.write("项目/春/项目卡.md", "## 当前状态\n[R1](../../change/春/交付.md)\n"
                   "沿用 [现行设计 · 第一版](迭代/首轮/README.md)。")
        self.assertTrue(any("现行设计入口" in e for e in check_docs.check(self.root)[0]))
        self.write("项目/春/迭代/首轮/README.md", "初始设计")
        self.assertTrue(any("未收录" in n for n in check_docs.check(self.root)[1]))
        self.write("spec/README.md", "[春](../项目/春/迭代/首轮/README.md)")
        self.assertEqual(check_docs.check(self.root)[:2], ([], []))

    def test_stale_entry_bad_anchor_rule_id_and_missing_reference(self):
        self.write("项目/README.md", "[春](春/项目卡.md) [R0](../change/春/交付.md)")
        self.write("规范/规则.md", "# 新标题\n[战斗 R3](../spec/春/战斗.md)\n[失效](无.md)")
        self.write("spec/春/战斗.md", "## R1 战斗\n## R1 追击")
        self.write("knowledge/春/经验.md", "# 经验")
        self.write("knowledge/春/遗漏.md", "未登记")
        errors = "\n".join(check_docs.check(self.root)[0])
        for message in ("不一致", "失效章节", "无 R3", "重复编号", "缺少同项目", "失效路径", "行号超出", "未收录"):
            self.assertIn(message, errors)

    def test_history_and_overlap_are_advisory(self):
        self.write("change/春/草案.md", "新方案")
        self.write("change/README.md", "[草案](春/草案.md)\n[交付](春/交付.md)")
        paragraph = "这是一个只用来测试相似段落检测的中文示例，保留相同的表达不应阻碍正常使用。"
        self.write("AGENTS.md", paragraph)
        self.write("规范/规则.md", "# 标题\n" + paragraph + "补充说明。")
        errors, notes, _ = check_docs.check(self.root, duplicates=True)
        self.assertFalse(errors)
        self.assertTrue(any("请区分" in n for n in notes))
        self.assertTrue(any("可能重复" in n for n in notes))


if __name__ == "__main__":
    unittest.main()
