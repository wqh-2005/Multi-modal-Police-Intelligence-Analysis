"""用 220 条人工审核结论生成 1000 题的金标 v1.2，并给出双轨指标。

约束：
  - 只改「前 1000 题」的金标副本，不动 案例数据.json，也不动 v1.1 原件
  - 只有案例编号出现在整理表里的题才可能变；其余保持原样
  - 每条改动写入 erratum.jsonl（原值/新值/来源批次）

用法：
  python experiments/KEO/tools/apply_erratum_1000.py
产物：
  output/v1.1/questions/全量版/question_metadata_head1000_v1.2.jsonl
  output/results/label_review/erratum.jsonl
  output/results/label_review/metrics_dual.json
"""
from __future__ import annotations

import io
import json
import os
from collections import Counter

from openpyxl import load_workbook

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
KEO = os.path.join(REPO, "experiments", "KEO")
V11 = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "question_metadata_head1000.jsonl")
V12 = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "question_metadata_head1000_v1.2.jsonl")
XLSX = os.path.join(KEO, "temp", "220条整理后.xlsx")
BATCH = os.path.join(KEO, "output", "v1.1", "results", "member_compare1000_001", "answers.jsonl")
OUT_DIR = os.path.join(KEO, "output", "results", "label_review")
ERRATUM = os.path.join(OUT_DIR, "erratum.jsonl")
DUAL = os.path.join(OUT_DIR, "metrics_dual.json")


def read_jsonl(path):
    with io.open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def load_corrections() -> dict[str, dict]:
    ws = load_workbook(XLSX).active
    heads = [c.value for c in ws[1]]
    idx = {name: heads.index(name) + 1 for name in ("案例id", "原金标", "改后金标", "数据来源")}
    result = {}
    for row in range(2, ws.max_row + 1):
        case_id = ws.cell(row=row, column=idx["案例id"]).value
        if not case_id:
            continue
        result[str(case_id)] = {
            "old": ws.cell(row=row, column=idx["原金标"]).value,
            "new": ws.cell(row=row, column=idx["改后金标"]).value,
            "source": ws.cell(row=row, column=idx["数据来源"]).value,
        }
    return result


def compute_metrics(answers: list[dict], gold: dict[str, str | None]) -> dict:
    import sys
    sys.path.insert(0, REPO)
    from experiments.KEO.core.evaluation.metrics import compute
    return compute(answers, gold)


def main() -> int:
    v11 = read_jsonl(V11)
    fix = load_corrections()
    print(f"v1.1 金标 {len(v11)} 条；整理表 {len(fix)} 条")

    erratum = []
    v12 = []
    for row in v11:
        case_id = (row.get("origin_source_ids") or [None])[0]
        new_row = dict(row)
        if case_id in fix:
            old = row.get("gold_category")
            new = fix[case_id]["new"]
            if new and new != old:
                new_row["gold_category"] = new
                new_row["label_version"] = "v1.2"
                erratum.append({
                    "question_id": row["question_id"], "case_id": case_id,
                    "old": old, "new": new, "source": fix[case_id]["source"],
                })
        v12.append(new_row)

    os.makedirs(OUT_DIR, exist_ok=True)
    with io.open(V12, "w", encoding="utf-8") as handle:
        for row in v12:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    with io.open(ERRATUM, "w", encoding="utf-8") as handle:
        for row in erratum:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"v1.2 已写入：{V12}")
    print(f"  实际改动 {len(erratum)} 条（整理表 220 条中其余为「不变」或未在 1000 题内）")

    # 双轨指标
    answers = read_jsonl(BATCH)
    g11 = {r["question_id"]: r.get("gold_category") for r in v11}
    g12 = {r["question_id"]: r.get("gold_category") for r in v12}
    m11 = compute_metrics(answers, g11)
    m12 = compute_metrics(answers, g12)

    dual = {"v1.1": {}, "v1.2": {}}
    print()
    print(f"  {'方法':10} {'v1.1 Acc':>10} {'v1.2 Acc':>10} {'变化':>8} "
          f"{'v1.1 F1':>9} {'v1.2 F1':>9} {'变化':>8}")
    for method in sorted(m11):
        a = m11[method]; b = m12.get(method, {})
        dual["v1.1"][method] = {"accuracy": a["accuracy"], "macro_f1": a["macro_f1"],
                                "correct": a["correct"], "total": a["total"]}
        if b:
            dual["v1.2"][method] = {"accuracy": b["accuracy"], "macro_f1": b["macro_f1"],
                                    "correct": b["correct"], "total": b["total"]}
            print(f"  {method:10} {a['accuracy']*100:9.2f}% {b['accuracy']*100:9.2f}% "
                  f"{(b['accuracy']-a['accuracy'])*100:+7.2f} "
                  f"{a['macro_f1']:9.4f} {b['macro_f1']:9.4f} {b['macro_f1']-a['macro_f1']:+8.4f}")
    with io.open(DUAL, "w", encoding="utf-8") as handle:
        json.dump({"metrics": dual, "erratum_count": len(erratum)}, handle,
                  ensure_ascii=False, indent=2)
    print(f"\n  双轨指标已写入：{DUAL}")

    # 改动按类别
    pairs = Counter((e["old"], e["new"]) for e in erratum)
    print("\n  改动最多的 5 组：")
    for (old, new), count in pairs.most_common(5):
        print(f"    {old} -> {new}  {count} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
