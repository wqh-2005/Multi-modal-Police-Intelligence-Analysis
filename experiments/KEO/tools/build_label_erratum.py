"""生成「疑似错标」修订清单：供人工确认式复核。

选取规则（不涉及回答方法本身，只看模型判类与金标是否一致）：
  A 强怀疑：三方法判类完全一致，但都不同于金标
  B 不确定：三方法之间存在分歧

每条附：
  - 原文中命中"其他类别特征词"的句子作为依据（帮助判断，不是结论）
  - 三种方法的判类
人工只需在「确认」列填 同意/不同意，并在「改为」填最终类别。

用法：
  python experiments/KEO/tools/build_label_erratum.py
产物：
  experiments/KEO/output/results/label_review/修订清单_1000.csv
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
from collections import Counter, defaultdict

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
KEO = os.path.join(REPO, "experiments", "KEO")
BATCH = os.path.join(KEO, "output", "v1.1", "results", "member_compare1000_001")
QUESTIONS = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "questions_head1000.jsonl")
GOLD = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "question_metadata_head1000.jsonl")
OUT_DIR = os.path.join(KEO, "output", "results", "label_review")
METHODS = ("direct", "text_rag", "graph_rag")

# 各类别的特征词，用来提取依据句（只用于提示，不作判定）
FEATURES = {
    "刷单返利类": r"刷单|返利|任务|垫付|做单",
    "冒充电商物流客服类": r"客服|订单|理赔|退款|快递|物流|会员",
    "虚假网络投资理财类": r"投资|理财|股票|证券|基金|虚拟币|收益|创业板|炒股",
    "虚假贷款类": r"贷款|放款|额度|手续费|保证金|解冻",
    "虚假征信类": r"征信|白条|校园贷|不良记录|清除.*数据|信用",
    "虚假购物服务类": r"商品|购物|发货|订单|代购|购买",
    "冒充公检法及政府机关类": r"公安|警察|检察院|法院|通缉|涉案|洗钱",
    "冒充领导熟人类": r"领导|同事|熟人|亲戚|朋友",
    "网络游戏产品虚假交易类": r"游戏|装备|账号|代练|点卡",
    "网络婚恋、交友类": r"婚恋|交友|相亲|恋爱|男朋友|女朋友",
}


def read_jsonl(path):
    with io.open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def evidence(text: str, gold: str, predicted: str) -> str:
    """从原文里挑出与「预测类别」相关的句子，作为人工判断的线索。"""
    pattern = FEATURES.get(predicted or "")
    if not pattern:
        return ""
    hits = [s for s in re.split(r"[。！？；]", text) if re.search(pattern, s)]
    return ("｜".join(hits[:2]))[:160]


def main() -> int:
    gold = {r["question_id"]: r.get("gold_category") for r in read_jsonl(GOLD)}
    origin = {r["question_id"]: (r.get("origin_source_ids") or [""])[0] for r in read_jsonl(GOLD)}
    questions = {r["question_id"]: r.get("question", "") for r in read_jsonl(QUESTIONS)}
    pred = defaultdict(dict)
    for row in read_jsonl(os.path.join(BATCH, "answers.jsonl")):
        pred[row["question_id"]][row["method"]] = row.get("predicted_category")

    strong, mixed = [], []
    for qid, g in gold.items():
        if not g:
            continue
        votes = [pred[qid].get(m) for m in METHODS]
        if len(set(votes)) == 1:
            if votes[0] != g:
                strong.append((qid, votes[0]))
        else:
            top = Counter(votes).most_common(1)[0][0]
            if top:
                mixed.append((qid, top))

    os.makedirs(OUT_DIR, exist_ok=True)
    out = os.path.join(OUT_DIR, "修订清单_1000.csv")
    with io.open(out, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["题号", "案例编号", "原金标", "direct", "text_rag", "graph_rag",
                         "分级", "多数判类", "原文依据（命中的句子）", "原文前200字",
                         "确认(同意/不同意)", "改为类别", "备注"])
        for grade, rows in (("A强怀疑", strong), ("B不确定", mixed)):
            for qid, top in sorted(rows):
                votes = [pred[qid].get(m) for m in METHODS]
                text = (questions.get(qid) or "").replace("\n", " ")
                writer.writerow([qid, origin.get(qid, ""), gold[qid], votes[0], votes[1], votes[2],
                                 grade, top, evidence(text, gold[qid], top), text[:200],
                                 "", "", ""])
    print(f"已生成：{out}")
    print(f"  A 强怀疑（三方法一致但异于金标）：{len(strong)} 条")
    print(f"  B 不确定（方法间有分歧）：{len(mixed)} 条")
    print(f"  合计 {len(strong) + len(mixed)} 条，需人工确认")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
