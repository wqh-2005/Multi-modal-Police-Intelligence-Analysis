"""把案例原文回填到人工审核表的「原文」列，只填空单元格，不动其它内容。

用法：
  python experiments/KEO/tools/fill_review_source.py \
      --xlsx experiments/KEO/temp/人工审核表_220.xlsx \
      --key-header 案例编号 --text-header 原文

行为：
  - 按「案例编号」从 案例数据.json 取「案情描述」
  - 只填「原文」列为空的单元格；已有内容（含人工填写）一律跳过
  - 其它任何列都不修改
  - 保存前自动备份为 <原名>.bak.<时间戳>.xlsx
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
from datetime import datetime

from openpyxl import load_workbook

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
CASES = os.path.join(REPO, "experiments", "KEO", "data", "v1.1", "full", "案例数据.json")


def main() -> int:
    parser = argparse.ArgumentParser(description="回填案例原文")
    parser.add_argument("--xlsx", required=True)
    parser.add_argument("--cases", default=CASES)
    parser.add_argument("--key-header", default="案例编号")
    parser.add_argument("--text-header", default="原文")
    parser.add_argument("--format", choices=("json", "text"), default="json",
                        help="json=整条记录（含 id/案情描述/案件类别）；text=只填案情描述")
    parser.add_argument("--out", default="", help="输出路径，默认覆盖 --xlsx")
    args = parser.parse_args()

    data = json.load(io.open(args.cases, encoding="utf-8"))
    texts = {}
    for row in data:
        if args.format == "json":
            texts[row["id"]] = json.dumps(row, ensure_ascii=False)
        else:
            texts[row["id"]] = row.get("案情描述", "")
    print(f"案例数据 {len(texts):,} 条，格式 {args.format}")

    wb = load_workbook(args.xlsx)
    ws = wb.active
    headers = [c.value for c in ws[1]]
    if args.key_header not in headers or args.text_header not in headers:
        raise SystemExit(f"表头不匹配，现有列：{headers}")
    key_col = headers.index(args.key_header) + 1
    text_col = headers.index(args.text_header) + 1
    print(f"关键列 {args.key_header}=第{key_col}列，目标列 {args.text_header}=第{text_col}列")

    filled = skipped = missing = 0
    misses = []
    for row in range(2, ws.max_row + 1):
        cell = ws.cell(row=row, column=text_col)
        if cell.value not in (None, ""):
            skipped += 1
            continue
        case_id = ws.cell(row=row, column=key_col).value
        text = texts.get(str(case_id).strip()) if case_id else None
        if not text:
            missing += 1
            if len(misses) < 5:
                misses.append(case_id)
            continue
        cell.value = text
        filled += 1

    backup = f"{args.xlsx}.bak.{datetime.now():%Y%m%d%H%M%S}.xlsx"
    shutil.copy2(args.xlsx, backup)
    print(f"已备份：{backup}")
    target = args.out or args.xlsx
    try:
        wb.save(target)
        print(f"已保存：{target}")
    except PermissionError:
        alt = target.replace(".xlsx", "_已回填.xlsx")
        wb.save(alt)
        print(f"目标文件被占用，另存为：{alt}")
    print(f"  回填 {filled} 行；跳过（已有内容）{skipped} 行；未找到原文 {missing} 行")
    if misses:
        print(f"  未命中案例号示例：{misses}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
