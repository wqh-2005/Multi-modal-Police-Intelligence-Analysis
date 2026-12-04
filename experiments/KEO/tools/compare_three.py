"""三版对比：提示词（原始 / 11类标准）× 标签（v1.1 / v1.2）。"""
from __future__ import annotations

import io
import json
import os
import sys
from collections import defaultdict
from math import comb

REPO = r"D:\desktop\Code\pycode\multimodal-police-analysis"
KEO = os.path.join(REPO, "experiments", "KEO")
V11 = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "question_metadata_head1000.jsonl")
V12 = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "question_metadata_head1000_v1.2.jsonl")
BASE = os.path.join(KEO, "output", "v1.1", "results", "member_compare1000_001", "answers.jsonl")
STD = os.path.join(KEO, "output", "v1.1", "results", "std1000_v2", "answers.jsonl")
OUT = os.path.join(KEO, "output", "results", "label_review", "compare_three.json")
METHODS = ("direct", "text_rag", "graph_rag")


def rows(path):
    with io.open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def load_answers(path):
    pred = defaultdict(dict)
    for row in rows(path):
        if row.get("status") == "ok":
            pred[row["question_id"]][row["method"]] = row.get("predicted_category")
    return pred


def score(pred, gold, qs):
    out = {}
    for method in METHODS:
        correct = sum(1 for q in qs if pred[q].get(method) == gold[q])
        tp, fp, fn = defaultdict(int), defaultdict(int), defaultdict(int)
        for q in qs:
            g, p = gold[q], pred[q].get(method)
            if p == g:
                tp[g] += 1
            else:
                fn[g] += 1
                if p:
                    fp[p] += 1
        f1s = []
        for c in set(list(tp) + list(fn) + list(fp)):
            precision = tp[c] / (tp[c] + fp[c]) if tp[c] + fp[c] else 0
            recall = tp[c] / (tp[c] + fn[c]) if tp[c] + fn[c] else 0
            f1s.append(2 * precision * recall / (precision + recall) if precision + recall else 0)
        out[method] = {"acc": correct / len(qs), "f1": sum(f1s) / len(f1s) if f1s else 0,
                       "correct": correct}
    return out


def mcnemar(pred, gold, qs, a, b):
    b01 = sum(1 for q in qs if pred[q].get(a) != gold[q] and pred[q].get(b) == gold[q])
    b10 = sum(1 for q in qs if pred[q].get(a) == gold[q] and pred[q].get(b) != gold[q])
    n = b01 + b10
    p = 1.0 if n == 0 else min(1.0, 2 * sum(comb(n, i) for i in range(min(b01, b10) + 1)) / 2 ** n)
    return b01, b10, p


def main() -> int:
    e11 = {r["question_id"]: r.get("gold_category") for r in rows(V11)}
    e12 = {r["question_id"]: r.get("gold_category") for r in rows(V12)}
    base = load_answers(BASE)
    std = load_answers(STD)
    qs = [q for q in e12 if e12[q] and q in base and q in std]
    print(f"共同题 {len(qs)}")

    table = {}
    for label_name, gold in (("v1.1", e11), ("v1.2", e12)):
        for prompt_name, pred in (("原始", base), ("11类标准", std)):
            table[f"{prompt_name}|{label_name}"] = score(pred, gold, qs)

    print(f"\n  {'提示词':10}{'标签':7}{'direct':>10}{'text_rag':>11}{'graph_rag':>11}   (Accuracy)")
    for key in ("原始|v1.1", "原始|v1.2", "11类标准|v1.1", "11类标准|v1.2"):
        m = table[key]
        print(f"  {key.split('|')[0]:10}{key.split('|')[1]:7}"
              f"{m['direct']['acc']*100:9.2f}%{m['text_rag']['acc']*100:10.2f}%"
              f"{m['graph_rag']['acc']*100:10.2f}%")
    print(f"\n  {'提示词':10}{'标签':7}{'direct':>10}{'text_rag':>11}{'graph_rag':>11}   (Macro-F1)")
    for key in ("原始|v1.1", "原始|v1.2", "11类标准|v1.1", "11类标准|v1.2"):
        m = table[key]
        print(f"  {key.split('|')[0]:10}{key.split('|')[1]:7}"
              f"{m['direct']['f1']:10.4f}{m['text_rag']['f1']:11.4f}{m['graph_rag']['f1']:11.4f}")

    # 提示词改动的配对检验（v1.2 标签下）
    print("\n  提示词改动的配对检验（v1.2 标签，原始 vs 11类标准）:")
    sig = {}
    for method in METHODS:
        b01, b10, p = mcnemar(std, e12, qs, method, method) if False else (0, 0, 0)
        # 逐题比较同一方法在两版提示词下的对错
        win = sum(1 for q in qs if base[q].get(method) != e12[q] and std[q].get(method) == e12[q])
        lose = sum(1 for q in qs if base[q].get(method) == e12[q] and std[q].get(method) != e12[q])
        n = win + lose
        p = 1.0 if n == 0 else min(1.0, 2 * sum(comb(n, i) for i in range(min(win, lose) + 1)) / 2 ** n)
        sig[method] = {"new_wins": win, "old_wins": lose, "p": p}
        print(f"    {method:10} 新提示词赢 {win:3} / 旧提示词赢 {lose:3}  p={p:.4f}"
              f"  {'显著' if p < 0.05 else '不显著'}")

    with io.open(OUT, "w", encoding="utf-8") as handle:
        json.dump({"table": table, "prompt_significance_v12": sig, "n": len(qs)},
                  handle, ensure_ascii=False, indent=2)
    print(f"\n  已写入 {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
