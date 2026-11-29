"""离线检索参数扫描：不调用回答模型，只评估检索质量。

对每个题只检索一次 top-10，然后在内存里比较多种截断/过滤策略：
  - top_k = 2/3/5/10（纯截断）
  - top-10 类别投票，只保留多数类证据（类别一致性过滤）
评估指标：
  purity    保留证据中与金标同类的比例
  vote_acc  多数类 == 金标 的比例（检索层能给出的类别信号强度）
  kept      平均保留条数
"""
import io
import json
import os
import sys
from collections import Counter

REPO = r"D:\desktop\Code\pycode\multimodal-police-analysis"
sys.path.insert(0, REPO)

from experiments.KEO.configs import config            # noqa: E402
from experiments.KEO.core.text_rag.retrieve import open_collection, retrieve  # noqa: E402
from experiments.KEO.models.embedder import Embedder  # noqa: E402

QUESTIONS = os.path.join(REPO, "experiments", "KEO", "output", "v1.1",
                         "questions", "Demo版", "questions.jsonl")
GOLD = os.path.join(REPO, "experiments", "KEO", "output", "v1.1",
                    "questions", "Demo版", "question_metadata.jsonl")
CASES = os.path.join(REPO, "experiments", "KEO", "output", "v1.1",
                     "build", "cases_build.jsonl")


def rows(path):
    with io.open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def truncate(categories, k):
    return categories[:k]


def vote_filter(categories, keep=3):
    if not categories:
        return []
    top = Counter(categories).most_common(1)[0][0]
    return [c for c in categories if c == top][:keep]


def evaluate(name, kept_lists, golds):
    purity = [sum(1 for c in kept if c == g) / len(kept)
              for kept, g in zip(kept_lists, golds) if kept]
    vote = [1 if kept and Counter(kept).most_common(1)[0][0] == g else 0
            for kept, g in zip(kept_lists, golds) if kept]
    kept_n = [len(k) for k in kept_lists if k]
    print(f"  {name:26} purity {sum(purity)/len(purity)*100:5.1f}%  "
          f"vote_acc {sum(vote)/len(vote)*100:5.1f}%  平均保留 {sum(kept_n)/len(kept_n):.1f} 条")


def main():
    gold = {r["question_id"]: r.get("gold_category") for r in rows(GOLD)}
    case_cat = {r["source_id"]: r.get("category") for r in rows(CASES)}
    questions = [r for r in rows(QUESTIONS) if r.get("question_type") == "case_judgment"]
    build_ids = set(l.strip() for l in io.open(
        os.path.join(REPO, "experiments", "KEO", "output", "v1.1", "build", "build_ids.txt"),
        encoding="utf-8") if l.strip())

    collection = open_collection()
    embedder = Embedder()
    cats_all, golds = [], []
    for index, q in enumerate(questions, start=1):
        result = retrieve(q["question"], collection, embedder, build_ids, top_k=10)
        srcs = [e.get("source_id") for e in (result.get("evidence") or [])]
        cats_all.append([case_cat.get(s) for s in srcs])
        golds.append(gold.get(q["question_id"]))
        if index % 50 == 0:
            print(f"  已检索 {index}/{len(questions)}", flush=True)

    print()
    evaluate("top_k=5（当前基线）", [truncate(c, 5) for c in cats_all], golds)
    evaluate("top_k=3", [truncate(c, 3) for c in cats_all], golds)
    evaluate("top_k=2", [truncate(c, 2) for c in cats_all], golds)
    evaluate("top_k=10（纯截断）", [truncate(c, 10) for c in cats_all], golds)
    evaluate("top10 + 类别投票保留2", [vote_filter(c, 2) for c in cats_all], golds)
    evaluate("top10 + 类别投票保留3", [vote_filter(c, 3) for c in cats_all], golds)


if __name__ == "__main__":
    main()
