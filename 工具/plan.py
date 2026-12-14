"""在策划目录内新建迭代、检查任务表或输出一张提示词。不会发送消息。"""
import argparse
import ntpath
import re
from graphlib import CycleError, TopologicalSorter
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "模板"
CARD_ID = re.compile(r"[PA][0-9]{2,}")
ROLES = {"P": "程序", "A": "美术"}
UNITY_ROOTS = {"assets", "packages", "projectsettings"}


def read(path):
    return path.read_text(encoding="utf-8-sig")


def create(path, content):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)


def check_segment(name):
    if (not re.fullmatch(r"[\w.-]+", name) or name.startswith(".") or name.endswith(".")
            or re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?", name)):
        raise ValueError(f"无效名称 {name!r}，请用中文、字母、数字、连字符或下划线")


def check_id(code):
    if not CARD_ID.fullmatch(code):
        raise ValueError(f"单号 {code!r} 无效，应为 P 或 A 加至少两位数字")


def new_iteration(project, iteration, cards, root=ROOT):
    """只建新目录，沿用已有项目卡。生成前先校验全部输入并读取模板。"""
    for name in (project, iteration):
        check_segment(name)
    if project == "工作台":
        raise ValueError("工作台是本目录自身的保留项目名")
    if len(set(cards)) != len(cards) or not cards:
        raise ValueError("单号不能重复或为空")
    for code in cards:
        check_id(code)

    base = root / "项目" / project
    dest = base / "迭代" / iteration
    if not dest.resolve().is_relative_to(root.resolve()):
        raise ValueError("迭代路径越出工作区")
    if dest.exists():
        raise ValueError(f"已有迭代，未覆盖 {dest}")
    project_card = read(TEMPLATES / "项目卡.md").replace("【项目】", project)
    docs = {p.name: read(p).replace("【项目】", project).replace("【迭代】", iteration)
            for p in (TEMPLATES / "迭代").glob("*.md")}
    row = next((line for line in docs["分工.md"].splitlines() if line.startswith("| P01 |")), None)
    if not row:
        raise ValueError("分工模板缺少 P01 示例行")
    board_rows = []
    for code in cards:
        template = read(TEMPLATES / "派单" / (ROLES[code[0]] + ".md"))
        docs[f"派单/{code}.md"] = template.replace("【单号】", code)
        board_rows.append(row.replace("P01", code).replace(
            "【交付物】", f"[【交付物】](派单/{code}.md)"))
    docs["分工.md"] = docs["分工.md"].replace(row, "\n".join(board_rows))

    dest.mkdir(parents=True, exist_ok=False)
    (dest / "派单").mkdir()
    if not (base / "项目卡.md").exists():
        create(base / "项目卡.md", project_card)
    for name, content in docs.items():
        create(dest / name, content)
    return dest


def rows(path):
    for number, line in enumerate(read(path).splitlines(), 1):
        if line.strip().startswith("|"):
            yield number, [cell.strip() for cell in line.strip().strip("|").split("|")]


def identifiers(path, prefix):
    result = set()
    for n, cells in rows(path):
        key = cells[0]
        if re.fullmatch(prefix + r"[0-9]+", key):
            if key in result:
                raise ValueError(f"{path.name} 第 {n} 行重复编号 {key}")
            if len(cells) < 2 or not all(cells) or "【" in "".join(cells):
                raise ValueError(f"{path.name} 第 {n} 行 {key} 未填写完整")
            result.add(key)
    if not result:
        raise ValueError(f"{path.name} 没有 {prefix} 编号")
    return result


def items(value):
    return [item.strip() for item in re.split("[、，,]", value)]


def resource_key(resource):
    """只做词法比较。带说明的范围保留原意，不访问工程或解析联接。"""
    quoted = len(resource) >= 2 and resource.startswith("`") and resource.endswith("`")
    name = (resource[1:-1].strip() if quoted else resource).replace("\\", "/")
    if not quoted and (re.search(r"\s", name) or ("/" not in name and name.casefold() not in UNITY_ROOTS)):
        return name.casefold(), None, False
    path = PureWindowsPath(ntpath.normpath(name))
    if not path.parts:
        raise ValueError(f"请明确独占写入范围 {resource}")
    directory = quoted or name.endswith("/") or path.parts[0].casefold() in UNITY_ROOTS
    return path.as_posix().casefold(), path, directory


def depends_on(tasks, code, target):
    """遇到实际重叠时才回溯，避免给每张单保存整条上游链。"""
    todo, seen = [code], {code}
    while todo:
        for parent in tasks[todo.pop()]:
            if parent == target:
                return True
            if parent not in seen:
                seen.add(parent)
                todo.append(parent)
    return False


def handoffs(tasks, people, paths, directories):
    """按依赖分组，保留跨组也能独立准备的任务。"""
    try:
        order = list(TopologicalSorter(tasks).static_order())
    except CycleError as exc:
        raise ValueError("循环依赖 " + " → ".join(exc.args[1])) from exc
    level, groups, previous, notes = {}, {}, {}, []
    for code in order:
        level[code] = 1 + max((level[p] for p in tasks[code]), default=0)
        groups.setdefault(level[code], []).append(code)
        person = people[code]
        other = previous.get(person.casefold())
        if other and not depends_on(tasks, code, other):
            notes.append(f"请核对「{person}」的 {other}、{code} 是否需要错开。")
        previous[person.casefold()] = code

    for code, path in paths:
        for parent in path.parents:
            other = directories.get(parent)
            if not other or code == other:
                continue
            first, second = (other, code) if level[other] < level[code] else (code, other)
            if not depends_on(tasks, second, first):
                raise ValueError(f"{other} 独占 {parent.as_posix()}/，与 {code} 写入 "
                                 f"{path.as_posix()} 重叠，请划分范围或明确交接前置")
            notes.append(f"{path.as_posix()} 涉及目录交接，{first} 先交，{second} 再写。")
    layers = " ／ ".join("、".join(groups[n]) for n in sorted(groups))
    return "\n".join([f"交接分层（同层无先后依赖，各单只需等自己的前置）　{layers}", *notes])


def prompt(folder, code, workflow_root=None):
    check_id(code)
    body = read(folder / "派单" / f"{code}.md").strip()
    lines = body.splitlines()
    if (not body.startswith("完成") or f"（{code}）" not in lines[0]
            or not {"需求", "验收"}.issubset(lines) or "回传" not in body):
        raise ValueError(f"{code} 缺少带单号的任务标题、需求、验收或回传说明")
    if "【" in body or "】" in body:
        raise ValueError(f"{code} 仍有模板占位符")
    if re.search("workflow|工作流", body, flags=re.IGNORECASE):
        raise ValueError(f"{code} 的基础单不能含工作流文字或入口")
    if workflow_root is None:
        return body
    if code[0] != "P":
        raise ValueError("美术单不支持程序工作流")
    skills = workflow_root / ".agents" / "skills"
    if (skills / "unity-workflow" / "SKILL.md").is_file():
        return "$unity-workflow " + body
    if (skills / "workflow" / "SKILL.md").is_file():
        return "[workflow](.agents/skills/workflow/) " + body
    raise ValueError("未找到接收工程的工作流技能，未添加入口")


def check(folder):
    fr = identifiers(folder / "系统设计.md", "FR")
    ac = identifiers(folder / "验收.md", "AC")
    tasks, writers, people = {}, {}, {}
    paths, directories = [], {}
    covered_fr, covered_ac = set(), set()
    for n, cells in rows(folder / "分工.md"):
        if not CARD_ID.fullmatch(cells[0]):
            continue
        if len(cells) != 8 or not all(cells):
            raise ValueError(f"分工.md 第 {n} 行应有 8 个非空字段")
        code, title, person, prior, owned, requirements, tests, status = cells
        if code in tasks:
            raise ValueError(f"重复单号 {code}")
        if "【" in "".join(cells):
            raise ValueError(f"{code} 分工表未填写完整")
        tasks[code] = [] if prior == "-" else items(prior)
        people[code] = person
        for resource in items(owned):
            key, path, directory = resource_key(resource)
            if not key or key == "-":
                raise ValueError(f"{code} 需要说明独占交付物")
            if key in writers:
                raise ValueError(f"{writers[key]} 与 {code} 同时写入 {resource}")
            writers[key] = code
            if path is not None:
                paths.append((code, path))
                if directory:
                    directories[path] = code
        covered_fr.update(items(requirements))
        covered_ac.update(items(tests))
    if not tasks:
        raise ValueError("分工.md 中没有有效任务")
    files = {p.stem for p in (folder / "派单").glob("*.md")}
    if set(tasks) != files:
        raise ValueError(f"分工与单据不一致 {sorted(set(tasks) ^ files)}")
    for code, prior in tasks.items():
        missing = set(prior) - set(tasks)
        if missing:
            raise ValueError(f"{code} 的前置不存在 {sorted(missing)}")
        prompt(folder, code)
    for defined, covered in ((fr, covered_fr), (ac, covered_ac)):
        if defined != covered:
            raise ValueError(f"未覆盖 {sorted(defined - covered)}，未定义 {sorted(covered - defined)}")
    summary = handoffs(tasks, people, paths, directories)
    return f"结构检查通过，{len(fr)} 项需求，{len(ac)} 个场景，{len(tasks)} 张单。\n{summary}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    new = commands.add_parser("new", help="按模板新建项目迭代，不覆盖旧文件")
    new.add_argument("project")
    new.add_argument("iteration")
    new.add_argument("cards", nargs="+", help="P01 P02 A01 等")
    verify = commands.add_parser("check", help="检查迭代目录中的表与单据")
    verify.add_argument("folder", type=Path)
    show = commands.add_parser("prompt", help="只输出一张提示词到终端")
    show.add_argument("folder", type=Path)
    show.add_argument("code")
    show.add_argument("--workflow", type=Path, metavar="接收工程根目录",
                      help="只在用户明确要求给本程序单加入口时使用")
    args = parser.parse_args()
    try:
        if args.cmd == "new":
            print(new_iteration(args.project, args.iteration, args.cards))
        elif args.cmd == "check":
            print(check(args.folder))
        else:
            print(prompt(args.folder, args.code, args.workflow))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
