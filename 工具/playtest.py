"""只读比较 CSV 中的玩法选择、成功率和耗时。每行是一种机制的一次尝试。"""
import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path
from statistics import median

FIELDS = "项目,场景,机制,来源,版本,参与号,尝试号,使用,结果,秒".split(",")
SOURCES = ("真人", "模拟", "真人加速", "模拟加速")


def samples(stream):
    reader = csv.reader(stream, strict=True)
    groups, seen = defaultdict(list), {}
    try:
        if next(reader, None) != FIELDS:
            raise ValueError("首行应为 " + ",".join(FIELDS))
        for row in reader:
            if not row:
                continue
            row = [value.strip() for value in row]
            line = reader.line_num
            if len(row) != len(FIELDS) or not all(row) or any(not s.isprintable() for s in row):
                raise ValueError(f"第 {line} 行需填齐 {len(FIELDS)} 列单行内容")
            group = tuple(row[:5])
            player, attempt, used, result, seconds = row[5:]
            if group[3].partition("/")[0] not in SOURCES:
                raise ValueError(f"第 {line} 行来源应为 {'、'.join(SOURCES)}，可用 / 补充条件")
            key = (group, player, attempt)
            if key in seen:
                raise ValueError(f"第 {line} 行与第 {seen[key]} 行的尝试重复")
            seen[key] = line
            if used not in ("0", "1") or result not in ("成功", "失败"):
                raise ValueError(f"第 {line} 行使用填 1 或 0，结果填成功或失败")
            try:
                elapsed = float(seconds)
            except ValueError:
                elapsed = math.nan
            if not math.isfinite(elapsed) or elapsed <= 0:
                raise ValueError(f"第 {line} 行秒数必须是有限正数")
            groups[group].append((player, used == "1", result == "成功", elapsed))
    except csv.Error as exc:
        raise ValueError(f"第 {reader.line_num} 行 CSV 格式有误，{exc}") from exc
    if not groups:
        raise ValueError("未找到试玩记录")
    return groups


def rate(n, total):
    return f"{n}/{total}（{n / total:.1%}）"


def report(stream):
    lines = []
    for group, rows in sorted(samples(stream).items()):
        players = {row[0] for row in rows}
        users = {row[0] for row in rows if row[1]}
        lines.append(" · ".join(group))
        lines.append(f"曾使用的参与号 {rate(len(users), len(players))}，"
                     f"使用次数 {rate(sum(row[1] for row in rows), len(rows))}")
        for used, label in ((True, "使用"), (False, "未使用")):
            subset = [row for row in rows if row[1] == used]
            if not subset:
                lines.append(f"  {label}　无样本，不能比较两种打法")
                continue
            count = len({row[0] for row in subset})
            wins = [row[3] for row in subset if row[2]]
            typical = f"成功耗时中位数 {median(wins):.2f} 秒" if wins else "无成功记录"
            note = "，参与号不足 5 个" if count < 5 else ""
            lines.append(f"  {label}　{count} 个参与号，成功率 {rate(len(wins), len(subset))}，"
                         f"{typical}{note}")
    lines.append("同一参与号可多次尝试。结果仅描述本组记录，不能推断因果或用模拟、加速结果估计真人正常体验。")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, help="UTF-8 试玩记录，字段和示例见工具说明")
    args = parser.parse_args()
    try:
        with args.csv.open(encoding="utf-8-sig", newline="") as stream:
            print(report(stream))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
