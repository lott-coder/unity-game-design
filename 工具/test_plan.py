import shutil
import tempfile
import unittest
from pathlib import Path

from plan import ROOT, check, new_iteration, prompt, read


class PlannerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "演练"
        shutil.copytree(ROOT / "示例" / "敌人遭遇", self.folder)

    def change(self, relative, old, new):
        path = self.folder / relative
        data = read(path)
        self.assertIn(old, data)
        path.write_text(data.replace(old, new, 1), encoding="utf-8")

    def test_samples(self):
        for folder in (self.folder, ROOT / "示例" / "结算按钮"):
            check(folder)
            for path in (folder / "派单").glob("*.md"):
                result = prompt(folder, path.stem)
                self.assertEqual(read(path).strip(), result)
                self.assertNotIn("workflow", result.lower())
                self.assertNotIn("工作流", result)

    def test_new_keeps_prior_work(self):
        created = new_iteration("新游戏", "首轮", ["P01", "A01"], self.root)
        card = created.parents[1] / "项目卡.md"
        card.write_text("保留项目资料", encoding="utf-8")
        self.assertIn("（A01）", read(created / "派单/A01.md"))
        self.assertIn("派单/A01.md", read(created / "分工.md"))
        with self.assertRaisesRegex(ValueError, "未覆盖"):
            new_iteration("新游戏", "首轮", ["P02"], self.root)
        with self.assertRaisesRegex(ValueError, "占位符"):
            prompt(created, "P01")
        new_iteration("新游戏", "次轮", ["P02"], self.root)
        self.assertEqual("保留项目资料", read(card))
        self.assertFalse((created / "派单/P02.md").exists())

    def test_reject_invalid_paths_and_duplicate_ids(self):
        for project, ids in [("../越界", ["P01"]), ("CON", ["P01"]),
                             ("项目", ["P01", "P01"]), ("项目", ["../卡片"])]:
            with self.assertRaises(ValueError):
                new_iteration(project, "首轮", ids, self.root)
        self.assertFalse((self.root / "项目").exists())

    def test_new_to_preview(self):
        dest = new_iteration("测试", "首次", ["A01"], self.root)
        sample = ROOT / "示例" / "结算按钮"
        shutil.copyfile(sample / "派单/A01.md", dest / "派单/A01.md")
        board = dest / "分工.md"
        body = read(board).replace("【交付物】", "三态按钮").replace(
            "【负责人】", "美术").replace("【独占写入】", "按钮源稿")
        board.write_text(body, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "FR1 未填写完整"):
            check(dest)
        (dest / "系统设计.md").write_text("| FR1 | 三态按钮 |", encoding="utf-8")
        (dest / "验收.md").write_text("| AC1 | 三张图 |\n| AC2 | 尺寸一致 |", encoding="utf-8")
        check(dest)
        self.assertEqual(prompt(sample, "A01"), prompt(dest, "A01"))

    def test_workflow_is_explicit_temporary_and_program_only(self):
        before = prompt(self.folder, "P02")
        with self.assertRaisesRegex(ValueError, "未找到"):
            prompt(self.folder, "P02", self.root)
        for name, prefix in (("workflow", "[workflow](.agents/skills/workflow/) "),
                             ("unity-workflow", "$unity-workflow ")):
            directory = self.root / ".agents" / "skills" / name
            directory.mkdir(parents=True)
            (directory / "SKILL.md").touch()
            self.assertEqual(prefix + before, prompt(self.folder, "P02", self.root))
            self.assertEqual(before, prompt(self.folder, "P02"))
            with self.assertRaisesRegex(ValueError, "美术单"):
                prompt(self.folder, "A01", self.root)
        self.change("派单/P02.md", "需求", "需求\n$unity-workflow")
        with self.assertRaisesRegex(ValueError, "基础单"):
            check(self.folder)

    def test_cycle(self):
        self.change("分工.md", "| - | 生成器", "| P05 | 生成器")
        with self.assertRaisesRegex(ValueError, "循环依赖"):
            check(self.folder)

    def test_owner_collision(self):
        self.change("分工.md", "行为状态、攻击序号", "行为状态、生成器")
        with self.assertRaisesRegex(ValueError, "同时写入"):
            check(self.folder)

    def test_normalized_duplicate_despite_dependency(self):
        self.change("分工.md", "动作交接清单", r"Assets\UI\.\Face.prefab")
        self.change("分工.md", "目标动画资源", "`assets/UI/Old/../FACE.prefab`")
        with self.assertRaisesRegex(ValueError, "A01 与 P04 同时写入"):
            check(self.folder)

    def test_parallel_directory_overlap_in_reverse_order(self):
        self.change("分工.md", "生成器", "assets/UI/Buttons/Claim.prefab")
        self.change("分工.md", "行为状态", r"Assets\UI")
        with self.assertRaisesRegex(ValueError, "P02.*P01.*Claim.prefab.*重叠"):
            check(self.folder)

    def test_quoted_paths_with_spaces(self):
        self.change("分工.md", "生成器", "`Game Art/Actors/`")
        self.change("分工.md", "行为状态", "`Game Art/Actors/Body.fbx`")
        with self.assertRaisesRegex(ValueError, "P01.*P02.*重叠"):
            check(self.folder)

    def test_directory_handoff_transitive_dependency_both_directions(self):
        self.change("分工.md", "动作交接清单", "Art/Models/、Runtime/State/Init.cs")
        self.change("分工.md", "主敌人预制体", "Art/Models/Enemy.prefab、Runtime/State/")
        result = check(self.folder)
        self.assertEqual(result.count("A01 先交，P05 再写"), 2)

    def test_distinguishes_sibling_names_and_scope_notes(self):
        self.change("分工.md", "生成器", "Assets/UI/、Assets/Actors/ 下角色")
        self.change("分工.md", "行为状态", "Assets/UI2/Image.png、Assets/Actors/B.fbx")
        self.assertNotIn("目录交接", check(self.folder))

    def test_same_person_warnings_use_actual_dependencies(self):
        self.change("分工.md", "生成 Session", "动画美术")
        self.change("分工.md", "装配 Session", "动画美术")
        result = check(self.folder)
        self.assertIn("P01、P02、P03、A01 ／ P04 ／ P05", result)
        self.assertIn("「动画美术」的 P01、A01", result)
        self.assertEqual(result.count("是否需要错开"), 1)

    def test_different_levels_do_not_imply_handoff(self):
        self.change("分工.md", "生成器", "Assets")
        self.change("分工.md", "目标动画资源", "Assets/Enemy/Run.anim")
        with self.assertRaisesRegex(ValueError, "P01.*P04.*重叠"):
            check(self.folder)

    def test_missing_dependency(self):
        self.change("分工.md", "| A01 | 目标动画资源", "| A99 | 目标动画资源")
        with self.assertRaisesRegex(ValueError, "前置不存在"):
            check(self.folder)

    def test_uncovered_and_unknown(self):
        self.change("分工.md", "AC1、AC2", "AC1、AC20")
        with self.assertRaisesRegex(ValueError, "AC2.*AC20"):
            check(self.folder)

    def test_missing_card(self):
        (self.folder / "派单/P03.md").unlink()
        with self.assertRaisesRegex(ValueError, "P03"):
            check(self.folder)


if __name__ == "__main__":
    unittest.main()
