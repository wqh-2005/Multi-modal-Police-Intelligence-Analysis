"""汇总 1000 题批次在 v1.1 / v1.2 两套标签下的全部指标，供报告引用。"""
from __future__ import annotations

import io
import json
import os
import sys
from collections import Counter, defaultdict
from math import comb

REPO = r"D:\desktop\Code\pycode\multimodal-police-analysis"
KEO = os.path.join(REPO, "experiments", "KEO")
V11 = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "question_metadata_head1000.jsonl")
V12 = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "question_metadata_head1000_v1.2.jsonl")
ANS = os.path.join(KEO, "output", "v1.1", "results", "member_compare1000_001", "answers.jsonl")
RET = os.path.join(KEO, "output", "v1.1", "results", "member_compare1000_001", "retrieval.jsonl")
ERR = os.path.join(KEO, "output", "results", "label_review", "erratum.jsonl")
CASES = os.path.join(KEO, "output", "v1.1", "build", "cases_build.jsonl")
OUT = os.path.join(KEO, "output", "results", "label_review", "analysis_1000.json")
METHODS = ("direct", "text_rag", "graph_rag")


def rows(path):
    with io.open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def metrics(pred, gold, qs):
    out = {}
    for method in METHODS:
        total = correct = 0
        tp = defaultdict(int); fp = defaultdict(int); fn = defaultdict(int)
        for q in qs:
            g = gold[q]
            p = pred[q].get(method)
            total += 1
            if p == g:
                correct += 1
                tp[g] += 1
            else:
                fn[g] += 1
                if p:
                    fp[p] += 1
        classes = sorted(set(list(tp) + list(fn) + list(fp)))
        f1s = {}
        for c in classes:
            precision = tp[c] / (tp[c] + fp[c]) if tp[c] + fp[c] else 0.0
            recall = tp[c] / (tp[c] + fn[c]) if tp[c] + fn[c] else 0.0
            f1s[c] = (2 * precision * recall / (precision + recall)) if precision + recall else 0.0
        support = Counter(gold[q] for q in qs)
        out[method] = {
            "accuracy": correct / total if total else 0,
            "correct": correct, "total": total,
            "macro_f1": sum(f1s.values()) / len(f1s) if f1s else 0,
            "per_class": {c: {"support": support.get(c, 0),
                              "acc": (tp[c] / support[c]) if support.get(c) else 0,
                              "f1": f1s[c],
                              "precision": (tp[c] / (tp[c] + fp[c])) if (tp[c] + fp[c]) else 0,
                              "recall": (tp[c] / (tp[c] + fn[c])) if (tp[c] + fn[c]) else 0}
                          for c in support},
        }
    return out


def mcnemar(pred, gold, qs, a, b):
    b01 = sum(1 for q in qs if pred[q].get(a) != gold[q] and pred[q].get(b) == gold[q])
    b10 = sum(1 for q in qs if pred[q].get(a) == gold[q] and pred[q].get(b) != gold[q])
    n = b01 + b10
    p = 1.0 if n == 0 else min(1.0, 2 * sum(comb(n, i) for i in range(min(b01, b10) + 1)) / 2 ** n)
    return {"b_only": b01, "a_only": b10, "p": p}


def retrieval_quality(pred, gold, qs):
    case_cat = {r["source_id"]: r.get("category") for r in rows(CASES)}
    ret = {(r["question_id"], r["method"]): r for r in rows(RET)}
    out = {}
    for method in ("text_rag", "graph_rag"):
        purities = []
        good, bad = [], []
        for q in qs:
            row = ret.get((q, method))
            if not row:
                continue
            cats = [case_cat.get(e.get("source_id")) for e in (row.get("evidence") or [])]
            if not cats:
                continue
            same = sum(1 for c in cats if c == gold[q])
            frac = same / len(cats)
            purities.append(frac)
            (good if frac >= 0.5 else bad).append(q)
        acc = lambda group: (sum(1 for q in group if pred[q].get(method) == gold[q]) / len(group) * 100) if group else 0
        out[method] = {
            "purity": sum(purities) / len(purities) * 100 if purities else 0,
            "hit_n": len(good), "hit_acc": acc(good),
            "miss_n": len(bad), "miss_acc": acc(bad),
        }
    return out


def main() -> int:
    v11 = rows(V11); v12 = rows(V12)
    e11 = {r["question_id"]: r.get("gold_category") for r in v11}
    e12 = {r["question_id"]: r.get("gold_category") for r in v12}
    pred = defaultdict(dict)
    for row in rows(ANS):
        pred[row["question_id"]][row["method"]] = row.get("predicted_category")
    qs = [q for q in e12 if e12[q]]

    m11 = metrics(pred, e11, qs)
    m12 = metrics(pred, e12, qs)
    sig = {}
    for a, b in (("direct", "text_rag"), ("direct", "graph_rag"), ("text_rag", "graph_rag")):
        sig[f"{a}_vs_{b}"] = {"v1.1": mcnemar(pred, e11, qs, a, b),
                              "v1.2": mcnemar(pred, e12, qs, a, b)}
    rq11 = retrieval_quality(pred, e11, qs)
    rq12 = retrieval_quality(pred, e12, qs)

    erratum = rows(ERR)
    pairs = Counter((e["old"], e["new"]) for e in erratum)
    by_new = Counter(e["new"] for e in erratum)
    by_old = Counter(e["old"] for e in erratum)

    # v1.2 下的错题去向
    confusions = {}
    for method in METHODS:
        c = Counter((e12[q], pred[q].get(method)) for q in qs if pred[q].get(method) != e12[q])
        confusions[method] = [{"gold": g, "pred": p, "n": n} for (g, p), n in c.most_common(10)]

    result = {
        "batch": "member_compare1000_001",
        "questions": len(qs),
        "v11": m11, "v12": m12,
        "significance": sig,
        "retrieval_v11": rq11, "retrieval_v12": rq12,
        "erratum": {"count": len(erratum), "by_old": dict(by_old), "by_new": dict(by_new),
                    "top_pairs": [{"old": o, "new": n, "n": c} for (o, n), c in pairs.most_common(10)]},
        "confusions_v12": confusions,
    }
    with io.open(OUT, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)

    print(f"已写入 {OUT}")
    for tag, m in (("v1.1", m11), ("v1.2", m12)):
        print(f"  [{tag}] " + "  ".join(
            f"{k}: {v['accuracy']*100:.2f}% / F1 {v['macro_f1']:.4f}" for k, v in m.items()))
    print("  检索质量 v1.2:", {k: (round(v['purity'],1), v['hit_acc'], v['miss_acc']) for k, v in rq12.items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
