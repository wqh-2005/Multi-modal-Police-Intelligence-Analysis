"""把「前 1000 题」批次导出为一个 JSON 数组，便于外部查看/交接。

输出字段：题号、案例编号、题干、金标类别、三方法判类、各自状态、
判对数量、疑似错标分级（A 强怀疑 / B 不确定 / 正常）。

用法：
    python experiments/KEO/tools/export_1000_json.py
产物：
    experiments/KEO/temp/questions_1000.json
"""
from __future__ import annotations

import io
import json
import os
from collections import Counter, defaultdict

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
KEO = os.path.join(REPO, "experiments", "KEO")
BATCH = os.path.join(KEO, "output", "v1.1", "results", "member_compare1000_001")
QUESTIONS = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "questions_head1000.jsonl")
GOLD = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "question_metadata_head1000.jsonl")
OUT = os.path.join(KEO, "temp", "questions_1000.json")
METHODS = ("direct", "text_rag", "graph_rag")


def read_jsonl(path):
    with io.open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def main() -> int:
    questions = read_jsonl(QUESTIONS)
    gold_rows = read_jsonl(GOLD)
    gold = {r["question_id"]: r.get("gold_category") for r in gold_rows}
    origin = {r["question_id"]: (r.get("origin_source_ids") or [""])[0] for r in gold_rows}

    pred = defaultdict(dict)
    status = defaultdict(dict)
    for row in read_jsonl(os.path.join(BATCH, "answers.jsonl")):
        pred[row["question_id"]][row["method"]] = row.get("predicted_category")
        status[row["question_id"]][row["method"]] = row.get("status")

    records = []
    for row in questions:
        qid = row["question_id"]
        g = gold.get(qid)
        votes = [pred[qid].get(m) for m in METHODS]
        correct = sum(1 for v in votes if g and v == g)
        if len(set(votes)) == 1 and votes[0] != g:
            grade = "A强怀疑"
        elif len(set(votes)) > 1:
            grade = "B不确定"
        else:
            grade = "正常"
        records.append({
            "question_id": qid,
            "case_id": origin.get(qid, ""),
            "question_type": row.get("question_type"),
            "question": row.get("question"),
            "gold_category": g,
            "predictions": {m: pred[qid].get(m) for m in METHODS},
            "gen_status": {m: status[qid].get(m) for m in METHODS},
            "correct_count": correct,
            "suspicion": grade,
        })

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as handle:
        json.dump(records, handle, ensure_ascii=False, indent=2)
    print(f"已生成：{OUT}")
    print(f"  记录数：{len(records)}")
    dist = Counter(r["suspicion"] for r in records)
    for k, v in dist.most_common():
        print(f"    {k}: {v}")
    print(f"  文件大小：{os.path.getsize(OUT)/1024/1024:.2f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
