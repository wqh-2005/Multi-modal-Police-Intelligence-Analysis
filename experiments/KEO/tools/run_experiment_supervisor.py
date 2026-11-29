"""run_experiment 守护：进程退出/断网后自动加 --resume 续跑，直到整批完成。

为什么需要：checkpoint 只保证"已完成的记录不丢"，不保证"进程死了会自己接着跑"。
断网、API 抖动、误关窗口都会让进程退出，无人值守时会停在半路。

行为：
  1. 反复执行 `run_experiment ... --resume`；
  2. 每轮结束统计 checkpoint 增量，两次无增量则判定卡死并退出；
  3. 批次数达到 方法数 × 题数 时正常退出；
  4. 失败后退避重试（30s → 300s，最多 30 次）。

用法：
    python experiments/KEO/tools/run_experiment_supervisor.py --run-dir <批次目录> -- \
        --questions ... --methods direct,text_rag,graph_rag --limit 1000 --run-id xxx --workers 3
    （`--` 之后的参数原样传给 run_experiment）
"""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import time
from datetime import datetime

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
MAX_ATTEMPTS = 30
MAX_STALLED = 2


def log(path: str, message: str) -> None:
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}"
    print(line, flush=True)
    with io.open(path, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def count_rows(path: str) -> int:
    if not os.path.exists(path):
        return 0
    with io.open(path, encoding="utf-8") as handle:
        return sum(1 for line in handle if line.strip())


def count_ok(run_dir: str) -> int:
    """按 answers.jsonl 统计成功条数。

    只数 checkpoint 行数会在"有失败记录"时提前判定完成——失败项虽已落盘，
    但仍需 --resume 重试。判完成必须以 status=ok 为准。
    """
    path = os.path.join(run_dir, "answers.jsonl")
    if not os.path.exists(path):
        return 0
    ok = 0
    with io.open(path, encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                if json.loads(line).get("status") == "ok":
                    ok += 1
            except Exception:
                continue
    return ok


def expected_total(run_dir: str) -> int:
    path = os.path.join(run_dir, "manifest.json")
    if not os.path.exists(path):
        return 0
    try:
        manifest = json.loads(io.open(path, encoding="utf-8").read())
        methods = manifest.get("methods") or []
        limit = manifest.get("limit") or manifest.get("question_count") or 0
        return len(methods) * int(limit)
    except Exception:
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="run_experiment 自动续跑守护")
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("args", nargs=argparse.REMAINDER, help="-- 之后传给 run_experiment 的参数")
    parsed = parser.parse_args()

    extra = [a for a in parsed.args if a != "--"]
    if not extra:
        parser.error("需要在 -- 之后给出 run_experiment 的参数")

    run_dir = os.path.abspath(parsed.run_dir)
    os.makedirs(run_dir, exist_ok=True)
    checkpoint = os.path.join(run_dir, "checkpoint.jsonl")
    log_path = os.path.join(run_dir, "supervisor.log")

    log(log_path, f"守护启动，批次目录 {run_dir}")
    stalled = 0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        before = count_rows(checkpoint)
        total = expected_total(run_dir)
        ok_before = count_ok(run_dir)
        if total and ok_before >= total:
            log(log_path, f"已完成 {ok_before}/{total}（status=ok），退出")
            return 0

        cmd = [sys.executable, "-u", "-m", "experiments.KEO.core.run_experiment",
               *extra, "--resume"]
        log(log_path, f"第 {attempt} 轮：当前 {before}/{total or '?'}，启动进程")
        code = subprocess.run(cmd, cwd=REPO).returncode

        after = count_rows(checkpoint)
        ok_after = count_ok(run_dir)
        total = expected_total(run_dir) or total
        log(log_path, f"第 {attempt} 轮结束 exit={code} 新增 {after - before} 条，"
                      f"累计 {after}，成功 {ok_after}/{total or '?'}")

        if total and ok_after >= total:
            log(log_path, "全部记录已成功，退出")
            return 0

        if after <= before:
            stalled += 1
            if stalled >= MAX_STALLED:
                log(log_path, "连续两轮无增量，判定卡死，退出。请人工检查网络与 API 配额")
                return 1
        else:
            stalled = 0

        wait = min(30 * attempt, 300)
        log(log_path, f"{wait} 秒后重试")
        time.sleep(wait)

    log(log_path, f"达到最大重试次数 {MAX_ATTEMPTS}，退出")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
