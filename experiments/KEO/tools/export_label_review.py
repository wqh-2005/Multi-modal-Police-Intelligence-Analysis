"""导出金标复核表：把三方法全错的题连原文、金标、三种预测一起列成 CSV。

用途：人工核对"标签是否正确"，区分「模型能力不足」与「标注错误 / 定义歧义」。
只读数据，不调用任何模型接口。

用法：
    python experiments/KEO/tools/export_label_review.py --limit 100
产物：
    experiments/KEO/output/results/label_review/复核表.csv   （UTF-8 BOM，Excel 直接打开）
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import random
from collections import Counter, defaultdict

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
KEO = os.path.join(REPO, "experiments", "KEO")
BATCH = os.path.join(KEO, "output", "v1.1", "results", "member_compare1000_001")
QUESTIONS = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "questions_head1000.jsonl")
GOLD = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "question_metadata_head1000.jsonl")
OUT_DIR = os.path.join(KEO, "output", "results", "label_review")

METHODS = ("direct", "text_rag", "graph_rag")


def read_jsonl(path):
    with io.open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(description="导出金标复核表")
    parser.add_argument("--limit", type=int, default=100, help="抽样题数")
    parser.add_argument("--text-chars", type=int, default=500, help="原文截断长度")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", default="", help="输出 CSV 路径，默认 复核表.csv")
    args = parser.parse_args()

    gold = {r["question_id"]: r.get("gold_category") for r in read_jsonl(GOLD)}
    origin = {r["question_id"]: (r.get("origin_source_ids") or [""])[0]
              for r in read_jsonl(GOLD)}
    questions = {r["question_id"]: r.get("question", "") for r in read_jsonl(QUESTIONS)}
    pred = defaultdict(dict)
    for row in read_jsonl(os.path.join(BATCH, "answers.jsonl")):
        pred[row["question_id"]][row["method"]] = row.get("predicted_category")

    all_wrong = [q for q, g in gold.items()
                 if g and all(pred[q].get(m) != g for m in METHODS)]
    print(f"三方法全错：{len(all_wrong)} 题")

    # 按金标类别分层抽样，保证易混类不被随机漏掉
    by_class = defaultdict(list)
    for q in all_wrong:
        by_class[gold[q]].append(q)
    random.seed(args.seed)
    picked: list[str] = []
    for cls, items in sorted(by_class.items()):
        random.shuffle(items)
        take = max(1, round(args.limit * len(items) / len(all_wrong)))
        picked.extend(items[:take])
    picked = picked[: args.limit]
    picked.sort()

    os.makedirs(OUT_DIR, exist_ok=True)
    out = args.out or os.path.join(OUT_DIR, "复核表.csv")
    # utf-8-sig 让 Excel 正确识别中文
    with io.open(out, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["question_id", "案例编号", "金标类别", "direct判", "text_rag判", "graph_rag判",
                         "三者是否一致", "原文（截断）", "复核结论", "建议类别", "备注"])
        for q in picked:
            g = gold[q]
            ds = [pred[q].get(m) for m in METHODS]
            same = "是" if len(set(ds)) == 1 else "否"
            text = (questions.get(q) or "").replace("\n", " ")[: args.text_chars]
            writer.writerow([q, origin.get(q, ""), g, ds[0], ds[1], ds[2], same, text, "", "", ""])

    # 附一张统计表，填完后可直接对照
    stat = Counter(gold[q] for q in picked)
    summary = os.path.join(OUT_DIR, "抽样分布.txt")
    with io.open(summary, "w", encoding="utf-8") as handle:
        handle.write(f"抽检 {len(picked)} 题，来自三方法全错的 {len(all_wrong)} 题\n\n")
        for cls, n in stat.most_common():
            handle.write(f"{cls:24} {n} 题\n")
        handle.write("\n复核结论只能填四种之一：\n")
        for opt in ("标签正确", "标签错误", "定义歧义", "信息不足"):
            handle.write(f"- {opt}\n")

    print(f"已生成：{out}")
    print(f"   附：{summary}")
    print(f"   抽检 {len(picked)} 题，覆盖 {len(stat)} 个类别")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
