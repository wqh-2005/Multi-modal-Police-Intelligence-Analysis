"""标签溯源：查任意一道题的金标从哪来，四层并列显示。

链路：
  源数据 案例数据.json（案件类别）
    → A 的 cases_eval.jsonl（category）
    → D 的 question_metadata_*.jsonl（gold_category）
    → 本次实验用的金标

用法：
  python experiments/KEO/tools/trace_label.py --question-id q00006
  python experiments/KEO/tools/trace_label.py --source-id case_000012
  python experiments/KEO/tools/trace_label.py --check 50      # 随机抽查 50 题一致性
"""
from __future__ import annotations

import argparse
import io
import json
import os
import random

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
KEO = os.path.join(REPO, "experiments", "KEO")
SOURCE = os.path.join(KEO, "data", "v1.1", "full", "案例数据.json")
A_EVAL = os.path.join(REPO, "temp", "person_a_v1.1_d_评估原文", "d", "cases_eval.jsonl")
D_META = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "question_metadata_full.jsonl")
D_QUESTIONS = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "questions_full.jsonl")
BATCH = os.path.join(KEO, "output", "v1.1", "results", "member_compare1000_001", "answers.jsonl")

_cache: dict = {}


def read_jsonl(path):
    if path in _cache:
        return _cache[path]
    rows = []
    if os.path.exists(path):
        with io.open(path, encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle if line.strip()]
    _cache[path] = rows
    return rows


def source_map():
    if "source" in _cache:
        return _cache["source"]
    data = json.load(io.open(SOURCE, encoding="utf-8"))
    _cache["source"] = {row["id"]: row for row in data}
    return _cache["source"]


def show(question_id: str | None, source_id: str | None) -> int:
    meta = {r["question_id"]: r for r in read_jsonl(D_META)}
    questions = {r["question_id"]: r.get("question", "") for r in read_jsonl(D_QUESTIONS)}
    a_eval = {r["source_id"]: r for r in read_jsonl(A_EVAL)}
    src = source_map()
    preds = {}
    for row in read_jsonl(BATCH):
        preds.setdefault(row["question_id"], {})[row["method"]] = row.get("predicted_category")

    if question_id:
        if question_id not in meta:
            print(f"题库里没有 {question_id}")
            return 1
        record = meta[question_id]
        ids = record.get("origin_source_ids") or []
        sid = ids[0] if ids else None
    else:
        sid = source_id
        record = next((r for r in meta.values() if sid in (r.get("origin_source_ids") or [])), None)
        if record is None:
            print(f"底牌里找不到 source_id={sid}")
            return 1
        question_id = record["question_id"]

    print("=" * 62)
    print(f"题号 {question_id}   案例 {sid}")
    print("=" * 62)
    text = questions.get(question_id, "")
    print(f"【题干】{text[:200].replace(chr(10), ' ')}…")
    print()
    print(f"① 源数据 案例数据.json      案件类别 = {src.get(sid, {}).get('案件类别')}")
    print(f"② A 的 cases_eval.jsonl     category = {a_eval.get(sid, {}).get('category')}")
    print(f"③ D 的底牌                  gold_category = {record.get('gold_category')}")
    print()
    if question_id in preds:
        print("④ 三种方法判成：")
        for method in ("direct", "text_rag", "graph_rag"):
            print(f"     {method:10} {preds[question_id].get(method)}")
    layers = {src.get(sid, {}).get("案件类别"),
              a_eval.get(sid, {}).get("category"),
              record.get("gold_category")}
    print()
    print(f"四层是否一致：{'是' if len(layers - {None}) <= 1 else '否 → ' + str(layers)}")
    return 0


def check(n: int, seed: int) -> int:
    meta = read_jsonl(D_META)
    a_eval = {r["source_id"]: r.get("category") for r in read_jsonl(A_EVAL)}
    src = source_map()
    random.seed(seed)
    sample = random.sample(meta, min(n, len(meta)))
    same = 0
    diff = []
    for record in sample:
        ids = record.get("origin_source_ids") or []
        sid = ids[0] if ids else None
        values = {src.get(sid, {}).get("案件类别"), a_eval.get(sid), record.get("gold_category")}
        if len(values - {None}) <= 1:
            same += 1
        else:
            diff.append((record["question_id"], sid, values))
    print(f"随机抽查 {len(sample)} 题：一致 {same} / {len(sample)}")
    for row in diff[:10]:
        print(f"  不一致 {row[0]}  案例{row[1]}  {row[2]}")
    return 0 if not diff else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="金标溯源")
    parser.add_argument("--question-id")
    parser.add_argument("--source-id")
    parser.add_argument("--check", type=int, default=0, help="随机抽查 N 题的四层一致性")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    if args.check:
        return check(args.check, args.seed)
    if not args.question_id and not args.source_id:
        parser.error("请给 --question-id 或 --source-id，或用 --check N")
    return show(args.question_id, args.source_id)


if __name__ == "__main__":
    raise SystemExit(main())
