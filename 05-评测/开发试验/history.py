"""读取预热后交替运行表。change_pct 为正表示新版耗时增加。"""

import argparse
import json
import math
from pathlib import Path
import re
import sys
from decimal import Decimal


HEADER = [
    "工厂及数据类型", "明细行", "批次数", "旧版总耗时（秒）", "新版总耗时（秒）",
    "旧版结果登记（秒）", "新版结果登记（秒）",
]
COUNT = r"(?:[0-9]+|[1-9][0-9]{0,2}(?:,[0-9]{3})+)"
SECONDS = r"[0-9]+(?:\.[0-9]+)?"


def parse_report(text):
    lines = text.splitlines()
    headings = [i for i, line in enumerate(lines)
                if re.fullmatch(r"##\s+预热后交替运行", line.strip())]
    if len(headings) != 1:
        raise ValueError("应有且仅有一个预热后交替运行章节")

    rows = []
    table_line = 0
    for i in range(headings[0] + 1, len(lines)):
        line = lines[i].strip()
        if re.match(r"#{1,6}\s", line):
            break
        if not line or (not table_line and "|" not in line):
            continue
        where = f"第 {i + 1} 行"
        if not (line.startswith("|") and line.endswith("|")):
            raise ValueError(f"{where} 表格边界缺失")
        cells = [cell.strip() for cell in line[1:-1].split("|")]
        if len(cells) != len(HEADER):
            raise ValueError(f"{where} 应有 {len(HEADER)} 列，实际 {len(cells)} 列")
        table_line += 1
        if table_line == 1:
            if cells != HEADER:
                raise ValueError(f"{where} 表头或列顺序错误")
            continue
        if table_line == 2:
            if not all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
                raise ValueError(f"{where} 表格分隔行错误")
            continue

        name, details, batches, old_text, new_text, old_reg, new_reg = cells
        if not name:
            raise ValueError(f"{where} 缺少样本名称")
        if not all(re.fullmatch(COUNT, x) for x in (details, batches)):
            raise ValueError(f"{where} 明细行或批次数非法")
        if not all(re.fullmatch(r"(?:小于\s*)?" + SECONDS, x) for x in (old_reg, new_reg)):
            raise ValueError(f"{where} 结果登记耗时非法")
        if not all(re.fullmatch(SECONDS, x) for x in (old_text, new_text)):
            raise ValueError(f"{where} 总耗时非法")
        old, new = Decimal(old_text), Decimal(new_text)
        if old == 0:
            raise ValueError(f"{where} 旧版总耗时必须大于零")
        change = (new - old) * 100 / old
        for value in (old, new, change):
            if not math.isfinite(float(value)) or (value and not float(value)):
                raise ValueError(f"{where} 数值超出可输出范围")
        rows.append(dict(name=name, old=float(old), new=float(new), change_pct=float(change)))
    if not rows:
        raise ValueError("预热后交替运行表无数据")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="UTF-8 Markdown 报告路径")
    args = parser.parse_args()
    try:
        rows = parse_report(args.report.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, ArithmeticError) as exc:
        parser.error(str(exc))
    print(json.dumps(rows, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
