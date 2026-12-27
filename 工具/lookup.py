"""按项目查 Markdown 章节。直接读取不依赖缓存。"""
import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
LINES = re.compile(r"L(\d+)(?:-L?(\d+))?")
LINK = re.compile(r"\[([^\]\n]*)\]\(([^)\n]+)\)")
AREAS = ("spec", "knowledge", "change")
EXCLUDED = {".git", ".vector-index", ".task-index", "__pycache__", "build", "builds",
            "temp", "library", "obj", "node_modules"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def local(root, path):
    path = path.resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"路径越出范围 {path}")
    return path


def markdown(root, path):
    path = local(root, path)
    if path.suffix.lower() != ".md" or path.relative_to(root).parts[0] in EXCLUDED:
        raise ValueError("仅读取工作区 Markdown 原文")
    raw = path.read_bytes()
    return sha(raw), raw.decode("utf-8-sig").splitlines()


def prose(lines):
    """保留原始行号，跳过围栏内的示例。"""
    fence = ""
    for n, line in enumerate(lines, 1):
        if fence:
            if re.fullmatch(r" {0,3}" + fence + fence[0] + r"*\s*", line):
                fence = ""
            continue
        marker = re.match(r" {0,3}(\x60{3,}|~{3,})", line)
        if marker:
            fence = marker[1]
            continue
        yield n, line


def headings(lines):
    for n, line in prose(lines):
        match = re.match(r" {0,3}(#{1,6})\s+(.+)", line)
        if match:
            yield n, len(match[1]), match[2].strip()


def section(lines, part):
    numbers = LINES.fullmatch(part)
    if numbers:
        start = int(numbers[1])
        end = int(numbers[2] or start)
        if start < 1 or not start <= end <= len(lines):
            raise ValueError(f"行号超出原文 {part}")
        return start, end
    titles = list(headings(lines))
    hits = [h for h in titles if h[2] == part]
    if not hits:
        hits = [h for h in titles if h[2].split(maxsplit=1)[0] == part]
    if len(hits) != 1:
        raise ValueError(f"标题匹配 {len(hits)} 处，请指定完整标题或行号")
    start, level, _ = hits[0]
    end = next((n - 1 for n, d, _ in titles if n > start and d <= level), len(lines))
    return start, end


def read(root, path, part):
    path = local(root, root / path)
    digest, lines = markdown(root, path)
    a, b = section(lines, part)
    info = f"{path.relative_to(root).as_posix()}#L{a}-L{b}  SHA-256 {digest}"
    return "\n".join([info] + lines[a - 1:b])


def sources(folder):
    """不跟随目录联接，也不让遍历失败被误判成删除。"""
    if not folder.exists():
        return
    with os.scandir(folder) as entries:
        for item in entries:
            if item.name.casefold() in EXCLUDED or item.is_symlink():
                continue
            path = Path(item.path)
            if item.is_dir(follow_symlinks=False):
                if path.resolve() == path:
                    yield from sources(path)
            elif path.suffix.casefold() == ".md" and item.is_file(follow_symlinks=False):
                yield path


def current_design(root, card, lines):
    """仅按项目卡的显式声明展开本项目一个迭代，不沿用普通链接。"""
    prefix = "沿用 [现行设计 · "
    if not any(line.startswith(prefix) for line in lines):
        return None
    a, b = section(lines, "当前状态")
    marks = [line for _, line in prose(lines[a:b]) if line.startswith(prefix)]
    if not marks:
        return None
    if len(marks) != 1 or marks[0].count("[现行设计 · ") != 1:
        raise ValueError("当前状态只能声明一个沿用的现行设计目录")
    match = re.match(r'沿用 \[现行设计 · [^\]]+\]\(迭代/([^\\/:*?"<>|#)]+)/README\.md\)', marks[0])
    if not match or match[1].endswith((".", " ")) or match[1].casefold() in EXCLUDED:
        raise ValueError("现行设计须指向本项目的 迭代/<目录名>/README.md")
    entry = card.parent / "迭代" / match[1] / "README.md"
    if local(root, entry) != entry or not entry.is_file():
        raise ValueError("现行设计入口不存在或跨目录")
    return entry.parent


def scope(root, project, area="spec", iteration=None, *, snapshot=None):
    for name in (project, iteration):
        if name is not None and (not name.strip() or name in (".", "..")
                                 or re.search(r'[\\/:*?"<>|]', name)):
            raise ValueError("项目及迭代必须是单个目录名")
    if area not in AREAS:
        raise ValueError("未知资料类型")
    base = root / "项目" / project
    folder = base / "迭代" / iteration if iteration else root / area / project
    paths = set()
    if not iteration and area == "spec":
        if project == "工作台":
            paths.update((root / "规范").glob("*.md"))
            paths.add(root / "AGENTS.md")
            paths.update((root / ".agents/skills").glob("unity-*/SKILL.md"))
        elif (base / "项目卡.md").is_file():
            card = base / "项目卡.md"
            if local(root, card) != card:
                raise ValueError("不沿用跨目录的项目卡")
            data = markdown(root, card)
            if snapshot is not None:
                snapshot[card] = data
            paths.add(card)
            design = current_design(root, card, data[1])
            if design:
                paths.update(sources(design))
    if local(root, folder) != folder:
        raise ValueError("请使用实际目录，避免跨项目检索")
    if any(local(root, p) != p for p in paths):
        raise ValueError("不沿用跨目录的链接")
    paths.update(sources(folder))
    return sorted(paths)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def cached(path):
    if not path.exists():
        return {}
    try:
        record = json.loads(path.read_bytes())
        body = record["files"]
        if isinstance(body, dict) and record["sha256"] == sha(encode(body)):
            return body
    except (KeyError, TypeError, ValueError, OSError):
        pass
    print("索引无法校验，已改查原文并尝试重建。", file=sys.stderr)
    return {}


def save(path, body):
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
            f.write(encode({"files": body, "sha256": sha(encode(body))}))
        os.replace(tmp, path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def documents(root, project, area, iteration, index):
    # 范围声明与搜索正文共用同一份项目卡。
    snapshot = {}
    paths = scope(root, project, area, iteration, snapshot=snapshot)
    old, current = {}, {}
    cache = None
    if index:
        key = sha(encode([project, area, iteration]))
        dest = root / ".vector-index" / "headings-v1" / (key + ".json")
        if dest.resolve() == dest:
            cache = dest
            old = cached(cache)
        else:
            print("索引路径异常，仅查原文。", file=sys.stderr)
    docs = []
    for path in paths:
        name = path.relative_to(root).as_posix()
        digest, lines = snapshot.get(path) or markdown(root, path)
        entry = old.get(name)
        if not entry or entry["hash"] != digest:
            entry = {"hash": digest, "titles": list(headings(lines))}
        current[name] = entry
        docs.append((name, lines, entry["titles"]))
    if cache and current != old:
        try:
            save(cache, current)
        except OSError as exc:
            print(f"未能同步索引，仅采用本次读取的原文。{exc}", file=sys.stderr)
    return docs


def find(root, project, terms, area="spec", iteration=None, index=False, limit=5):
    words = list(dict.fromkeys(t.casefold().strip() for t in terms))
    if not words or any(not t or not t.isprintable() for t in words) or not 1 <= limit <= 20:
        raise ValueError("请给出非空关键词，结果上限为 1 至 20")

    def count(text):
        return sum(w in text for w in words)

    def rank(text):
        # 正文优于链接文字，两者均优于仅出现在地址或锚点里的词。
        folded = text.casefold()
        return count(LINK.sub(r"\1", folded)), count(LINK.sub(" ", folded)), count(folded)

    hits = []
    for name, lines, titles in documents(root, project, area, iteration, index):
        cuts = list(titles)
        if not cuts or cuts[0][0] != 1:
            cuts.insert(0, (1, 0, ""))
        parents = {}
        for i, (start, level, title) in enumerate(cuts):
            end = cuts[i + 1][0] if i + 1 < len(cuts) else len(lines) + 1
            parents = {d: s for d, s in parents.items() if d < level}
            ancestors = " ".join(parents.values())
            title = LINK.sub(r"\1", title)
            parents[level] = title.casefold()
            block = lines[start - 1:end - 1]
            body = "\n".join(block).casefold()
            if not any(w in body for w in words) or not all(w in body or w in ancestors for w in words):
                continue
            # 多词查询中，标题命中一个词、其余词藏在地址里，也要排在可见命中之后。
            visible_body = LINK.sub(r"\1", body)
            visible_hits = count(visible_body)
            coverage = count(visible_body + "\n" + ancestors)
            score = (bool(visible_hits), coverage, count(title.casefold()), visible_hits, count(LINK.sub(" ", body)))
            offset = max(range(len(block)), key=lambda i: rank(block[i]))
            line = block[offset].strip()
            visible = LINK.sub(r"\1", line)
            if count(visible.casefold()):
                line = visible
            first = min(line.casefold().index(w) for w in words if w in line.casefold())
            left = max(0, first - 24)
            snippet = ("…" if left else "") + line[left:left + 90]
            if offset and title:
                snippet = title[:42] + " · " + snippet
            if not visible_hits:
                snippet = "仅链接地址命中 · " + snippet
            elif coverage < len(words):
                snippet = "部分词仅在链接地址中 · " + snippet
            hits.append((tuple(-s for s in score), name, start, end - 1, start + offset, snippet))
    return [f"{name}#L{a}-L{b}  L{n} {text}"
            for _, name, a, b, n, text in sorted(hits)[:limit]]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    get = sub.add_parser("read", help="按完整标题、R 编号或 L3-L8 核对原文")
    get.add_argument("path")
    get.add_argument("part")
    search = sub.add_parser("find", help="同段包含所有关键词，默认项目卡、现行规格和显式沿用的设计")
    search.add_argument("project")
    search.add_argument("terms", nargs="+")
    where = search.add_mutually_exclusive_group()
    where.add_argument("--area", choices=AREAS, default="spec")
    where.add_argument("--iteration")
    search.add_argument("--limit", type=int, default=5)
    search.add_argument("--index", action="store_true", help="按范围复用标题索引，每次验证源文件")
    args = vars(cli.parse_args())
    try:
        if args.pop("command") == "read":
            print(read(ROOT, **args))
        else:
            hits = find(ROOT, **args)
            if hits:
                print("\n".join(hits))
            elif args["area"] == "spec" and not args["iteration"]:
                print("本范围未命中。经验用 --area knowledge，历史用 --area change，其他迭代用 --iteration 目录名。")
            else:
                print("本范围未命中，请核对项目、资料类型或关键词。")
    except (OSError, ValueError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
