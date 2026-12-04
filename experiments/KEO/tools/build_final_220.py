"""把两批人工审核结果合并成一张 220 条的整理表。

语义（按审核时的约定）：
  前 110 条：同意 = 同意「多数判类」→ 改后 = 多数判类
             不同意 = 不同意多数判类 → 改后 = 「改为类别」（缺失则保持原金标）
  后 110 条：同意 = 同意「原金标」  → 改后 = 原金标
             不同意 = 原金标有误     → 改后 = 「改为类别」（缺失则保持原金标）

用法：
  python experiments/KEO/tools/build_final_220.py
产物：
  experiments/KEO/temp/220条整理后.xlsx
"""
from __future__ import annotations

import os
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
TEMP = os.path.join(REPO, "experiments", "KEO", "temp")
FRONT = os.path.join(TEMP, "前110条最终版.xlsx")
BACK = os.path.join(TEMP, "后110条最终版.xlsx")
OUT = os.path.join(TEMP, "220条整理后.xlsx")

CANON = {"其他类": "其它类", "虚假征信": "虚假征信类", "虚假购物类": "虚假购物服务类",
         "虚假购物": "虚假购物服务类", "虚假贷款": "虚假贷款类", "刷单返利": "刷单返利类",
         "冒充电商物流客服": "冒充电商物流客服类", "虚假网络投资理财": "虚假网络投资理财类",
         "冒充领导熟人": "冒充领导熟人类", "冒充公检法": "冒充公检法及政府机关类",
         "网络游戏产品虚假交易": "网络游戏产品虚假交易类", "网络婚恋、交友": "网络婚恋、交友类"}


def canon(value, fallback):
    text = str(value).strip() if value else ""
    if not text:
        return fallback, False
    text = CANON.get(text, text)
    return text, text != fallback


def read_sheet(path):
    ws = load_workbook(path).active
    heads = [c.value for c in ws[1]]
    idx = {name: heads.index(name) + 1 for name in
           ("案例编号", "原金标", "多数判类", "确认(同意/不同意)", "改为类别") if name in heads}
    rows = []
    for r in range(2, ws.max_row + 1):
        get = lambda name: ws.cell(row=r, column=idx[name]).value if name in idx else None
        rows.append({
            "case_id": get("案例编号"),
            "gold": str(get("原金标")).strip() if get("原金标") else "",
            "majority": str(get("多数判类")).strip() if get("多数判类") else "",
            "confirm": str(get("确认(同意/不同意)")).strip() if get("确认(同意/不同意)") else "",
            "corrected": get("改为类别"),
        })
    return rows


def main() -> int:
    front = read_sheet(FRONT)[:110]
    back = read_sheet(BACK)[:110]
    print(f"前 110 读取 {len(front)} 行，后 110 读取 {len(back)} 行")

    records = []
    for item in front:
        if item["confirm"] == "同意":
            new, changed = canon(item["majority"], item["gold"])
        elif item["confirm"] == "不同意":
            new, changed = canon(item["corrected"], item["gold"])
        else:
            new, changed = item["gold"], False
        records.append({**item, "new": new, "changed": changed,
                        "source": "前110条最终版", "reviewed": bool(item["confirm"])})
    for item in back:
        if item["confirm"] == "不同意":
            new, changed = canon(item["corrected"], item["gold"])
        else:
            new, changed = item["gold"], False
        records.append({**item, "new": new, "changed": changed,
                        "source": "后110条最终版", "reviewed": bool(item["confirm"])})

    wb = Workbook()
    ws = wb.active
    ws.title = "220条整理后"
    ws.append(["案例id", "序号", "原金标", "改后金标", "数据来源"])
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")
        cell.fill = PatternFill("solid", fgColor="DDEBF7")
    for width, letter in zip((16, 8, 22, 22, 18), "ABCDE"):
        ws.column_dimensions[letter].width = width

    fill_changed = PatternFill("solid", fgColor="FFEB9C")
    fill_unreviewed = PatternFill("solid", fgColor="D9D9D9")
    for index, rec in enumerate(records, start=1):
        ws.append([rec["case_id"], index, rec["gold"], rec["new"], rec["source"]])
        row = ws.max_row
        if not rec["reviewed"]:
            for col in range(1, 6):
                ws.cell(row=row, column=col).fill = fill_unreviewed
        elif rec["changed"]:
            for col in (3, 4):
                ws.cell(row=row, column=col).fill = fill_changed
    ws.freeze_panes = "A2"
    wb.save(OUT)

    changed = sum(1 for r in records if r["changed"])
    unreviewed = sum(1 for r in records if not r["reviewed"])
    print(f"已生成：{OUT}")
    print(f"  总行数 {len(records)}   改后≠原 {changed} 条   未审核 {unreviewed} 条（灰色，保持原金标）")
    print(f"  黄色底 = 改了标签；灰色底 = 未审核")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
