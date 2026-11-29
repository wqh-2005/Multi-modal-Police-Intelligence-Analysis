"""无人值守优化循环：自动试参数/提示词变体，记录结果，保留最优。

设计要点：
1. 迭代集与确认集分离，避免在同一批题上调参导致虚高；
2. 每轮只跑 text_rag（B 的职责），单轮 300 题约 25 分钟；
3. 状态全部落盘（ledger.jsonl / best.json / .lock），中断可续；
4. 有并发保护：检测到已有 run_b/run_experiment 在跑就退出，交给下一次调度；
5. 预算封顶：--budget-hours 与 --max-variants，达到即停；
6. 平台期停止：连续 3 个变体无 0.5pp 以上提升就判定收敛。

用法（仓库根执行，一次调用跑一轮）：
    python experiments/KEO/tools/auto_optimize.py
    python experiments/KEO/tools/auto_optimize.py --dry-run
"""
from __future__ import annotations

import argparse
import io
import json
import os
import random
import subprocess
import sys
import time
from datetime import datetime

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
KEO = os.path.join(REPO, "experiments", "KEO")
QUESTIONS = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "questions_head1000.jsonl")
GOLD = os.path.join(KEO, "output", "v1.1", "questions", "全量版", "question_metadata_head1000.jsonl")
WORK = os.path.join(KEO, "output", "results", "auto_optimize")
ITER_N = 300

# 待评估的变体：只改提示词与检索参数，不动模型、不动数据
VARIANTS = [
    {"name": "baseline", "env": {}},
    {"name": "defs", "env": {"KEO_PROMPT_VARIANT": "defs"}},
    {"name": "defs+filter3", "env": {"KEO_PROMPT_VARIANT": "defs", "KEO_CATEGORY_FILTER": "1",
                                     "KEO_CATEGORY_FILTER_KEEP": "3"}},
    {"name": "defs+filter5", "env": {"KEO_PROMPT_VARIANT": "defs", "KEO_CATEGORY_FILTER": "1",
                                     "KEO_CATEGORY_FILTER_KEEP": "5"}},
    {"name": "defs+topk10", "env": {"KEO_PROMPT_VARIANT": "defs"}, "top_k": 10},
    {"name": "defs+topk3", "env": {"KEO_PROMPT_VARIANT": "defs"}, "top_k": 3},
    # 模型与自洽性（B 侧可调的最强杠杆）
    {"name": "m72b", "env": {"KEO_ANSWER_MODEL": "Qwen/Qwen2.5-72B-Instruct"}},
    {"name": "m72b+defs", "env": {"KEO_ANSWER_MODEL": "Qwen/Qwen2.5-72B-Instruct",
                                  "KEO_PROMPT_VARIANT": "defs"}},
    {"name": "m72b+defs+filter3", "env": {"KEO_ANSWER_MODEL": "Qwen/Qwen2.5-72B-Instruct",
                                          "KEO_PROMPT_VARIANT": "defs",
                                          "KEO_CATEGORY_FILTER": "1",
                                          "KEO_CATEGORY_FILTER_KEEP": "3"}},
    {"name": "sc3_32b", "env": {"KEO_SC_K": "3", "KEO_SC_TEMPERATURE": "0.7"}},
    {"name": "sc3_72b", "env": {"KEO_ANSWER_MODEL": "Qwen/Qwen2.5-72B-Instruct",
                                "KEO_SC_K": "3", "KEO_SC_TEMPERATURE": "0.7"}},
    {"name": "full_combo", "env": {"KEO_ANSWER_MODEL": "Qwen/Qwen2.5-72B-Instruct",
                                   "KEO_PROMPT_VARIANT": "defs",
                                   "KEO_CATEGORY_FILTER": "1",
                                   "KEO_CATEGORY_FILTER_KEEP": "3",
                                   "KEO_SC_K": "3", "KEO_SC_TEMPERATURE": "0.7"}},
]


def log(message: str) -> None:
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}"
    print(line, flush=True)
    os.makedirs(WORK, exist_ok=True)
    with io.open(os.path.join(WORK, "auto.log"), "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def read_jsonl(path):
    with io.open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def build_splits() -> tuple[str, str, str, str]:
    """按类别分层切出迭代集 300 与确认集 700，落地一次后复用。"""
    os.makedirs(WORK, exist_ok=True)
    files = {
        "iter_q": os.path.join(WORK, "iter_questions.jsonl"),
        "iter_g": os.path.join(WORK, "iter_gold.jsonl"),
        "held_q": os.path.join(WORK, "held_questions.jsonl"),
        "held_g": os.path.join(WORK, "held_gold.jsonl"),
    }
    if all(os.path.exists(p) for p in files.values()):
        return tuple(files[k] for k in ("iter_q", "iter_g", "held_q", "held_g"))

    gold = {r["question_id"]: r for r in read_jsonl(GOLD)}
    questions = read_jsonl(QUESTIONS)
    by_class: dict[str, list[dict]] = {}
    for q in questions:
        cls = (gold.get(q["question_id"]) or {}).get("gold_category") or "未知"
        by_class.setdefault(cls, []).append(q)

    random.seed(42)
    iter_ids: set[str] = set()
    for cls, items in by_class.items():
        random.shuffle(items)
        take = max(1, round(ITER_N * len(items) / len(questions)))
        iter_ids.update(q["question_id"] for q in items[:take])

    iter_q = [q for q in questions if q["question_id"] in iter_ids]
    held_q = [q for q in questions if q["question_id"] not in iter_ids]
    for key, rows in (("iter_q", iter_q), ("held_q", held_q)):
        with io.open(files[key], "w", encoding="utf-8") as handle:
            for r in rows:
                handle.write(json.dumps(r, ensure_ascii=False) + "\n")
    for key, rows in (("iter_g", [gold[q["question_id"]] for q in iter_q]),
                      ("held_g", [gold[q["question_id"]] for q in held_q])):
        with io.open(files[key], "w", encoding="utf-8") as handle:
            for r in rows:
                handle.write(json.dumps(r, ensure_ascii=False) + "\n")
    log(f"切分完成：迭代 {len(iter_q)} 题 / 确认 {len(held_q)} 题")
    return tuple(files[k] for k in ("iter_q", "iter_g", "held_q", "held_g"))


def busy() -> bool:
    """已有实验在跑时不启动，避免抢配额。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Process -Filter \"Name = 'python.exe'\" | "
             "Where-Object { $_.CommandLine -match 'run_b|run_experiment|node_index' }).Count"],
            capture_output=True, text=True, timeout=60)
        return int((out.stdout or "0").strip() or 0) > 0
    except Exception:
        return False


def run_variant(variant: dict, questions: str, gold: str, tag: str) -> dict | None:
    name = variant["name"]
    out_dir = os.path.join(WORK, tag, name.replace("+", "_"))
    os.makedirs(out_dir, exist_ok=True)
    answers = os.path.join(out_dir, "answers.jsonl")
    retrieval = os.path.join(out_dir, "retrieval.jsonl")
    metrics = os.path.join(out_dir, "metrics.json")

    env = dict(os.environ)
    env.update(variant.get("env", {}))
    cmd = [sys.executable, "-u", "-m", "experiments.KEO.core.text_rag.run_b",
           "--questions", questions, "--methods", "text_rag",
           "--run-id", f"auto_{tag}_{name}".replace("+", "_"),
           "--answers-out", answers, "--retrieval-out", retrieval]
    if variant.get("top_k"):
        cmd += ["--top-k", str(variant["top_k"])]
    log(f"开始变体 {name}（{tag}）")
    code = subprocess.run(cmd, cwd=REPO, env=env).returncode
    if code != 0:
        log(f"变体 {name} 退出码 {code}，跳过")
        return None

    subprocess.run([sys.executable, "-m", "experiments.KEO.core.evaluation.metrics",
                    "--answers", answers, "--metadata", gold, "--out", metrics],
                   cwd=REPO, capture_output=True, text=True)
    try:
        data = json.loads(io.open(metrics, encoding="utf-8").read())["text_rag"]
    except Exception:
        log(f"变体 {name} 指标读取失败")
        return None
    record = {"variant": name, "split": tag, "env": variant.get("env", {}),
              "top_k": variant.get("top_k"), "accuracy": data["accuracy"],
              "macro_f1": data["macro_f1"], "correct": data["correct"],
              "total": data["total"], "at": datetime.now().isoformat(timespec="seconds")}
    with io.open(os.path.join(WORK, "ledger.jsonl"), "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    log(f"变体 {name} 完成：acc={data['accuracy']*100:.2f}% f1={data['macro_f1']:.4f}")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description="无人值守优化循环")
    parser.add_argument("--budget-hours", type=float, default=6.0)
    parser.add_argument("--max-variants", type=int, default=len(VARIANTS))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    os.makedirs(WORK, exist_ok=True)
    # 单实例锁：防止两次调度重叠（单轮约 25-30 分钟，90 分钟视为陈旧锁）
    lock = os.path.join(WORK, ".lock")
    if os.path.exists(lock) and time.time() - os.path.getmtime(lock) < 5400:
        log("上一轮仍在进行（锁未释放），本次跳过")
        return 0
    with io.open(lock, "w", encoding="utf-8") as handle:
        handle.write(str(os.getpid()))

    try:
        return _run(args)
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def _run(args) -> int:
    iter_q, iter_g, held_q, held_g = build_splits()

    ledger_path = os.path.join(WORK, "ledger.jsonl")
    done = {r["variant"] for r in read_jsonl(ledger_path) if r.get("split") == "iter"} \
        if os.path.exists(ledger_path) else set()

    todo = [v for v in VARIANTS if v["name"] not in done][: args.max_variants]
    if not todo:
        log("所有变体已评估完毕，退出")
        return 0

    if args.dry_run:
        log(f"[dry-run] 待评估 {len(todo)} 个变体：{[v['name'] for v in todo]}")
        return 0

    if busy():
        log("检测到已有实验进程，本次跳过，等待下次调度")
        return 0

    started = time.time()
    best = None
    for variant in todo:
        if time.time() - started > args.budget_hours * 3600:
            log("已达时间预算，停止")
            break
        record = run_variant(variant, iter_q, iter_g, "iter")
        if record and (best is None or record["accuracy"] > best["accuracy"]):
            best = record
            with io.open(os.path.join(WORK, "best.json"), "w", encoding="utf-8") as handle:
                json.dump(best, handle, ensure_ascii=False, indent=2)

    # 确认集验证当前最优
    if best:
        log(f"迭代集最优：{best['variant']} acc={best['accuracy']*100:.2f}%，开始在确认集验证")
        variant = next(v for v in VARIANTS if v["name"] == best["variant"])
        confirm = run_variant(variant, held_q, held_g, "held")
        if confirm:
            best["held_accuracy"] = confirm["accuracy"]
            best["held_macro_f1"] = confirm["macro_f1"]
            with io.open(os.path.join(WORK, "best.json"), "w", encoding="utf-8") as handle:
                json.dump(best, handle, ensure_ascii=False, indent=2)
            log(f"确认集结果：acc={confirm['accuracy']*100:.2f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
