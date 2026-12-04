"""把待人工审核的题目/案例清单导出为 Excel，带判类线索与下拉选择。

输出列（与团队约定的表头一致）：
  题号 | 案例编号 | 原金标 | direct | text_rag | graph_rag | 分级 | 多数判类
  | 原文依据 | 原文前200 | 确认(同意/不同意) | 改为类别 | 备注

用法：
  python experiments/KEO/tools/build_review_xlsx.py
  python experiments/KEO/tools/build_review_xlsx.py --questions experiments/KEO/temp/questions.jsonl --out experiments/KEO/temp/人工审核表_133.xlsx
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
from collections import Counter, defaultdict

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
KEO = os.path.join(REPO, "experiments", "KEO")
BATCH = os.path.join(KEO, "output", "v1.1", "results", "member_compare1000_001")
GOLD = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "question_metadata_head1000.jsonl")
FULL = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "questions_full.jsonl")
METHODS = ("direct", "text_rag", "graph_rag")

FEATURES = {
    "刷单返利类": r"刷单|返利|任务|垫付|做单",
    "冒充电商物流客服类": r"客服|订单|理赔|退款|快递|物流|会员",
    "虚假网络投资理财类": r"投资|理财|股票|证券|基金|虚拟币|收益|创业板|炒股",
    "虚假贷款类": r"贷款|放款|额度|手续费|保证金|解冻",
    "虚假征信类": r"征信|白条|校园贷|不良记录|清除|信用",
    "虚假购物服务类": r"商品|购物|发货|代购|购买",
    "冒充公检法及政府机关类": r"公安|警察|检察院|法院|通缉|涉案|洗钱",
    "冒充领导熟人类": r"领导|同事|熟人|亲戚|朋友",
    "网络游戏产品虚假交易类": r"游戏|装备|账号|代练|点卡",
    "网络婚恋、交友类": r"婚恋|交友|相亲|恋爱|男朋友|女朋友",
}


def read_jsonl(path):
    with io.open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def clean(value):
    """去掉 Excel 不接受的控制字符（保留常规空白）。"""
    if not isinstance(value, str):
        return value
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value)


def evidence(text: str, predicted: str | None) -> str:
    pattern = FEATURES.get(predicted or "")
    if not pattern:
        return ""
    hits = [s for s in re.split(r"[。！？；]", text) if re.search(pattern, s)]
    return "｜".join(hits[:2])[:180]


def main() -> int:
    parser = argparse.ArgumentParser(description="导出人工审核 Excel")
    parser.add_argument("--questions", default=os.path.join(KEO, "temp", "questions.jsonl"))
    parser.add_argument("--out", default=os.path.join(KEO, "temp", "人工审核表.xlsx"))
    parser.add_argument("--from-csv", default="", help="从修订清单 CSV 取题号（按 CSV 顺序）")
    args = parser.parse_args()

    if args.from_csv:
        import csv
        qmap = {r["question_id"]: r.get("question", "")
                for r in read_jsonl(os.path.join(KEO, "output", "v1.1", "questions",
                                                 "全量版", "questions_head1000.jsonl"))}
        with io.open(args.from_csv, encoding="utf-8-sig") as handle:
            ids = [row["题号"] for row in csv.DictReader(handle) if row.get("题号")]
        items = [{"question_id": qid, "question": qmap.get(qid, "")} for qid in ids]
        print(f"从 CSV 读取 {len(items)} 条题号（顺序保留）")
    else:
        items = read_jsonl(args.questions)
    gold_rows = {r["question_id"]: r for r in read_jsonl(GOLD)}
    answers = defaultdict(dict)
    for row in read_jsonl(os.path.join(BATCH, "answers.jsonl")):
        answers[row["question_id"]][row["method"]] = row.get("predicted_category")

    wb = Workbook()
    ws = wb.active
    ws.title = "人工审核"
    headers = ["题号", "案例编号", "原金标", "direct", "text_rag", "graph_rag",
               "分级", "多数判类", "原文依据", "原文前200",
               "确认(同意/不同意)", "改为类别", "备注"]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.fill = PatternFill("solid", fgColor="DDEBF7")

    widths = [10, 14, 20, 18, 18, 18, 10, 20, 50, 50, 16, 20, 24]
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=index).column_letter].width = width

    grades = Counter()
    for item in items:
        qid = item["question_id"]
        meta = gold_rows.get(qid, {})
        gold = meta.get("gold_category")
        case_id = (meta.get("origin_source_ids") or [""])[0]
        votes = [answers[qid].get(m) for m in METHODS]
        if len(set(votes)) == 1 and votes[0] != gold:
            grade = "A强怀疑"
        elif len(set(votes)) > 1:
            grade = "B不确定"
        else:
            grade = "正常"
        grades[grade] += 1
        majority = Counter([v for v in votes if v]).most_common(1)[0][0] if any(votes) else ""
        text = (item.get("question") or "").replace("\n", " ")
        ws.append([clean(v) for v in
                   (qid, case_id, gold, votes[0], votes[1], votes[2], grade, majority,
                    evidence(text, majority), text[:200], "", "", "")])

    # 确认列下拉
    dv = DataValidation(type="list", formula1='"同意,不同意"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"K2:K{ws.max_row}")

    # 分级着色
    fill_a = PatternFill("solid", fgColor="FFC7CE")
    fill_b = PatternFill("solid", fgColor="FFEB9C")
    for row in range(2, ws.max_row + 1):
        grade = ws.cell(row=row, column=7).value
        if grade == "A强怀疑":
            ws.cell(row=row, column=7).fill = fill_a
        elif grade == "B不确定":
            ws.cell(row=row, column=7).fill = fill_b

    ws.freeze_panes = "A2"
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    wb.save(args.out)

    print(f"已生成：{args.out}")
    print(f"  待审 {len(items)} 条")
    for k, v in grades.most_common():
        print(f"    {k}: {v}")
    print(f"  文件大小：{os.path.getsize(args.out)/1024:.1f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
