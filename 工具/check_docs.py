"""只读核对策划工作台的入口、链接和规则。仅检查本地相对链接。"""
import argparse
import os
import re
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import unquote

from lookup import LINK, LINES, ROOT, current_design, headings, markdown, prose, section

RULE = re.compile(r"^(R[0-9]+)(?=\s|$)")
ID = re.compile(r"^(?:[A-Z]+-\d+|R\d+)(?=\s|$)")
VERSION = re.compile(r"适用版本\s*(\d+(?:\.\d+)+)")


def slug(title):
    return re.sub(r"[^\w -]", "", title.casefold()).replace(" ", "-")


def links(lines):
    for n, line in prose(lines):
        for label, href in LINK.findall(re.sub(r"\x60[^\x60]*\x60", "", line)):
            path, _, anchor = href.partition("#")
            path = unquote(path)
            if not re.match(r"^(?:[a-zA-Z][\w+.-]*:|[/\\])", path):
                yield n, label, path, unquote(anchor)


def active(root):
    for folder in ("spec", "knowledge", "规范", ".agents/skills", "模板", "示例", "工具"):
        yield from (root / folder).rglob("*.md")
    yield from (root / "项目").glob("*/项目卡.md")
    for name in ("AGENTS.md", "README.md", "项目/README.md", "change/README.md"):
        yield root / name


def duplicate_candidates(pages):
    # 只比较规范性长段落，不将合理重申当成错误。
    seen = []
    for path, lines in sorted(pages.items()):
        if path.parts[0] not in ("AGENTS.md", "规范", ".agents") and path.parts[:2] != ("spec", "工作台"):
            continue
        for n, line in enumerate(lines, 1):
            body = re.sub(r"\W+", "", LINK.sub(r"\1", line))
            if len(body) < 32:
                continue
            for other, j, text in seen:
                if path != other:
                    match = SequenceMatcher(None, body, text, autojunk=False)
                    if match.quick_ratio() >= .82 and match.ratio() >= .82:
                        yield f"{path}:{n} 与 {other}:{j} 可能重复"
            seen.append((path, n, body))


def check(root=ROOT, duplicates=False):
    pages, errors, notes = {}, [], []
    refs, rules = defaultdict(list), defaultdict(set)
    for path in sorted(active(root)):
        if not path.is_file():
            errors.append(f"缺少入口 {path.relative_to(root)}")
            continue
        name = path.relative_to(root)
        lines = pages[name] = markdown(root, path)[1]
        if name.parts[0] == "spec" and name.name != "README.md":
            for n, _, title in headings(lines):
                m = RULE.match(title)
                if m:
                    if m[1] in rules[name]:
                        errors.append(f"{name}:{n} 重复编号 {m[1]}")
                    rules[name].add(m[1])
            if not rules[name]:
                errors.append(f"{name} 缺少 R 编号")
        for n, label, link, anchor in links(lines):
            # 并列工作区、岗位工程与外部站点不在核查范围内。
            dest = Path(os.path.abspath(path.parent / link if link else path))
            if not dest.is_relative_to(root) or not dest.resolve().is_relative_to(root):
                continue
            target = dest.relative_to(root)
            refs[name].append((n, label, target))
            if not dest.exists():
                errors.append(f"{name}:{n} 失效路径 {link}")
            elif anchor and target.suffix == ".md":
                content = pages.get(target)
                if content is None:
                    content = markdown(root, dest)[1]
                if LINES.fullmatch(anchor):
                    try:
                        section(content, anchor)
                    except ValueError as exc:
                        errors.append(f"{name}:{n} {target} {exc}")
                elif anchor.casefold() not in {slug(h[2]) for h in headings(content)}:
                    errors.append(f"{name}:{n} 失效章节 {target}#{anchor}")

    def targets(page):
        return {t for _, _, t in refs[page]}

    changes = Path("change/README.md")
    projects = Path("项目/README.md")
    catalogs = {key: targets(Path(key) / "README.md") for key in ("spec", "knowledge", "change", "项目")}
    for area in ("spec", "knowledge", "change"):
        for file in sorted((root / area).rglob("*.md")):
            doc = file.relative_to(root)
            if doc.name != "README.md" and doc not in catalogs[area]:
                errors.append(f"{area}/README.md 未收录 {doc}")
    for name, entries in refs.items():
        for n, label, target in entries:
            if target in rules:
                for num in re.findall(r"\bR\d+\b", label):
                    if num not in rules[target]:
                        errors.append(f"{name}:{n} {target} 无 {num}")
    for spec in rules:
        if not any(t.parts[:2] == ("change", spec.parts[1]) for t in targets(spec)):
            errors.append(f"{spec} 缺少同项目变更依据")

    # 对照首条变更记录，不据此推断可玩版本。
    published = {}
    for _, _, target in refs[changes]:
        if len(target.parts) >= 3 and target.parts[0] == "change":
            published.setdefault(target.parts[1], target)
    for card in sorted(p for p in pages if p.name == "项目卡.md" and p.parts[0] == "项目"):
        project = card.parts[1]
        rows = {n for n, _, t in refs[projects] if t == card}
        if len(rows) != 1:
            errors.append(f"{projects} 应有一行指向 {card}")
        try:
            a, b = section(pages[card], "当前状态")
        except ValueError as exc:
            errors.append(f"{card} 当前状态缺失或重复 · {exc}")
            continue
        def milestone(entries):
            return [(t, ID.match(s)[0] if ID.match(s) else "") for s, t in entries
                    if t.parts and t.parts[0] == "change"][:1]
        latest = milestone((s, t) for n, s, t in refs[card] if a <= n <= b)
        indexed = milestone((s, t) for n, s, t in refs[projects] if n in rows)
        try:
            design = current_design(root, root / card, pages[card])
            if latest and not design and not any(p.parts[1] == project for p in rules):
                notes.append(f"{card} 已有变更，未找到同项目规格或显式沿用的现行设计，请核对检索范围")
            if design and (design / "README.md").relative_to(root) not in catalogs["spec"]:
                notes.append(f"spec/README.md 未收录 {card} 沿用的现行设计入口")
        except ValueError as exc:
            errors.append(f"{card} {exc}")
        if indexed != latest or (latest and latest[0][0].parts[1:2] != (project,)):
            errors.append(f"{projects} 与 {card} 的当前记录链接或编号不一致")
        if project in published and (not latest or latest[0][0] != published[project]):
            notes.append(f"{card} 请区分当前记录与最近变更 {published[project]}")
    desk = Path("spec/工作台/策划协作.md")
    if desk in pages:
        version = VERSION.search("\n".join(pages[desk]))
        release = published.get("工作台")
        label = next((s for _, s, t in refs[changes] if t == release), "")
        if not version or not release or release not in targets(desk) or version[1] not in label.split():
            errors.append(f"{desk} 适用版本与变更导航不一致")
    if duplicates:
        notes.extend(duplicate_candidates(pages))
    return errors, notes, len(pages)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--duplicates", action="store_true", help="提示不同规范可能重复的长段落")
    args = cli.parse_args()
    try:
        errors, notes, count = check(duplicates=args.duplicates)
    except (ValueError, OSError) as exc:
        cli.error(str(exc))
    for label, issues in (("错误", errors), ("提示", notes)):
        for issue in issues:
            print(label, issue)
    print(f"检查 {count} 份当前文档，{len(errors)} 项错误，{len(notes)} 项提示。")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
