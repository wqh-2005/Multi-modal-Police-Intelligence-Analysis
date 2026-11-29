"""把一次实验运行的结果归档落盘，便于日后复现与对比。

产物目录：experiments/KEO/output/results/archive/<run_id>_<日期>/
  answers.jsonl / retrieval.jsonl / metrics.json / evaluations.jsonl …
  run_manifest.json   本次运行的模型、参数、数据版本、指标、索引身份、校验和
  README.md           人读的说明

用法（仓库根执行）：
    .\\.venv\\Scripts\\python.exe experiments\\KEO\\tools\\archive_run.py --run-id run_demo_v2
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from datetime import datetime

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, REPO)

from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(REPO, ".env"))

KEO = os.path.join(REPO, "experiments", "KEO")
RESULTS = os.path.join(KEO, "output", "results")
DATA = os.path.join(KEO, "output", "v1.1")


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_jsonl(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with io.open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def kb_state() -> dict:
    try:
        from neo4j import GraphDatabase
        driver = GraphDatabase.driver(
            os.getenv("KEO_NEO4J_URI"),
            auth=(os.getenv("KEO_NEO4J_USER"), os.getenv("KEO_NEO4J_PASSWORD")),
        )
        with driver.session(database="neo4j") as session:
            row = session.run(
                "MATCH (k:KEOKnowledgeBase) RETURN k.status AS status, "
                "k.version AS version, k.embedding_fingerprint AS fingerprint"
            ).single()
            entities = session.run(
                "MATCH (e:KEOEntity) RETURN count(e) AS c").single()["c"]
            facts = session.run(
                "MATCH (f:KEOFact) RETURN count(f) AS c").single()["c"]
        driver.close()
        return {"status": row["status"], "version": row["version"],
                "fingerprint": row["fingerprint"],
                "entities": entities, "facts": facts}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {str(exc)[:60]}"}


def git_rev() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO,
                             capture_output=True, text=True, timeout=20)
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def main() -> int:
    parser = argparse.ArgumentParser(description="归档一次实验结果")
    parser.add_argument("--run-id", default="run_demo_v2")
    parser.add_argument("--out-dir", default="")
    parser.add_argument("--results-dir", default="", help="结果文件所在目录，默认 output/results")
    parser.add_argument("--questions", default="", help="本次实际使用的题库，默认 Demo 题库")
    parser.add_argument("--metadata", default="", help="本次实际使用的金标，默认 Demo 金标")
    args = parser.parse_args()

    sources_dir = args.results_dir or RESULTS
    questions_src = args.questions or os.path.join(DATA, "questions", "Demo版", "questions.jsonl")
    metadata_src = args.metadata or os.path.join(DATA, "questions", "Demo版", "question_metadata.jsonl")

    stamp = datetime.now().strftime("%Y%m%d")
    out = args.out_dir or os.path.join(RESULTS, "archive", f"{args.run_id}_{stamp}")
    os.makedirs(out, exist_ok=True)

    # 1) 复制结果与配置
    wanted = [
        (os.path.join(sources_dir, "answers.jsonl"), "answers.jsonl"),
        (os.path.join(sources_dir, "retrieval.jsonl"), "retrieval.jsonl"),
        (os.path.join(sources_dir, "metrics.json"), "metrics.json"),
        (os.path.join(sources_dir, "evaluations.jsonl"), "evaluations_previous.jsonl"),
        (os.path.join(sources_dir, "report.md"), "report_previous.md"),
        (questions_src, "questions.jsonl"),
        (metadata_src, "question_metadata.jsonl"),
        (os.path.join(DATA, "splits", "划分名单.json"), "划分名单.json"),
    ]
    files = {}
    for src, name in wanted:
        if not os.path.exists(src):
            continue
        dst = os.path.join(out, name)
        shutil.copy2(src, dst)
        files[name] = {"source": os.path.relpath(src, REPO),
                       "bytes": os.path.getsize(dst), "sha256": sha256(dst)}

    # 2) 统计
    answers = read_jsonl(os.path.join(RESULTS, "answers.jsonl"))
    by_method = Counter(a.get("method") for a in answers)
    status_by_method = Counter((a.get("method"), a.get("status")) for a in answers)
    cited = Counter(a.get("method") for a in answers if a.get("cited_evidence_ids"))

    metrics = {}
    mpath = os.path.join(RESULTS, "metrics.json")
    if os.path.exists(mpath):
        metrics = json.loads(io.open(mpath, encoding="utf-8").read())

    cache_path = os.path.join(KEO, "output", "test", "emb_journal.sqlite3")
    cache_rows = 0
    if os.path.exists(cache_path):
        try:
            import sqlite3
            con = sqlite3.connect(f"file:{cache_path}?mode=ro", uri=True)
            cache_rows = con.execute("SELECT count(*) FROM emb").fetchone()[0]
            con.close()
        except Exception:
            pass
    index_dir = os.path.join(KEO, "output", "index", "text_index")
    index_bytes = 0
    for root, _, names in os.walk(index_dir):
        for name in names:
            index_bytes += os.path.getsize(os.path.join(root, name))

    manifest = {
        "run_id": args.run_id,
        "archived_at": datetime.now().isoformat(timespec="seconds"),
        "git_commit": git_rev(),
        "models": {
            "answer": os.getenv("KEO_ANSWER_MODEL") or os.getenv("LLMMODEL"),
            "evaluator": os.getenv("KEO_EVAL_MODEL") or os.getenv("LLMMODEL"),
            "embedding": os.getenv("KEO_EMBEDDING_MODEL") or os.getenv("RAGENGING_MODEL"),
            "embedding_dimension": os.getenv("KEO_EMBEDDING_DIMENSION"),
        },
        "params": {
            "top_k": os.getenv("KEO_TOP_K", "5"),
            "answer_temperature": 0.0,
            "answer_max_tokens": os.getenv("KEO_ANSWER_MAX_TOKENS", "2048"),
            "chunk_window": 3,
            "chunk_min_chars": 8,
            "chunk_max_chars": 800,
        },
        "dataset": {
            "version": os.getenv("KEO_DATASET_VERSION", "v1.1"),
            "build_cases": 49289,
            "questions_demo": 203,
            "case_questions": 200,
            "global_questions": 3,
        },
        "index": {
            "text_chunks": 100751,
            "text_index_bytes": index_bytes,
            **kb_state(),
            "embedding_cache_rows": cache_rows,
        },
        "answers": {
            "total": len(answers),
            "by_method": dict(by_method),
            "status": {f"{k[0]}/{k[1]}": v for k, v in sorted(status_by_method.items())},
            "with_citations": dict(cited),
        },
        "metrics": metrics,
        "files": files,
    }
    with io.open(os.path.join(out, "run_manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)

    # 3) 人读说明
    rows = []
    for method in sorted(metrics):
        m = metrics[method]
        rows.append(f"| {method} | {m['total']} | {m['correct']} | "
                    f"{m['accuracy'] * 100:.2f}% | {m['macro_f1']:.4f} |")
    readme = f"""# 运行归档 {args.run_id}

归档时间：{manifest['archived_at']}
Git 提交：`{manifest['git_commit']}`

## 结果

| 方法 | 题数 | 正确 | Accuracy | Macro-F1 |
|---|---:|---:|---:|---:|
{os.linesep.join(rows)}

## 配置

| 项 | 值 |
|---|---|
| 回答模型 | `{manifest['models']['answer']}` |
| 评判模型 | `{manifest['models']['evaluator']}` |
| 向量模型 | `{manifest['models']['embedding']}`（{manifest['models']['embedding_dimension']} 维） |
| top_k | {manifest['params']['top_k']} |
| 回答温度 | {manifest['params']['answer_temperature']} |
| 题库 | Demo {manifest['dataset']['questions_demo']} 题（案例题 {manifest['dataset']['case_questions']} + 全局题 {manifest['dataset']['global_questions']}） |
| 建库案例 | {manifest['dataset']['build_cases']:,} |
| 文本 chunk | {manifest['index']['text_chunks']:,} |
| 图谱实体 / 事实 | {manifest['index'].get('entities', 0):,} / {manifest['index'].get('facts', 0):,} |
| 知识库状态 | {manifest['index'].get('status')} |
| 向量缓存 | {manifest['index']['embedding_cache_rows']:,} 条 |

## 文件

| 文件 | 说明 |
|---|---|
| `answers.jsonl` | 格式 1.4，三方法全部回答（{manifest['answers']['total']} 条） |
| `retrieval.jsonl` | 格式 1.3，text_rag 与 graph_rag 的检索结果 |
| `metrics.json` | 分类指标（Accuracy / Macro-F1 / 逐类明细） |
| `evaluations_previous.jsonl` | 上一轮五维评分（`run_demo_v1`，与本轮答案不对应，仅留档） |
| `questions.jsonl` / `question_metadata.jsonl` | 本次使用的题库与金标 |
| `划分名单.json` | 60/40 划分，确保建库范围可追溯 |
| `run_manifest.json` | 机器可读的完整清单（含每个文件的 SHA256） |

## 复现

```powershell
python -m experiments.KEO.core.text_rag.build_index
python -m experiments.KEO.core.text_rag.run_b --questions questions.jsonl \\
  --methods direct,text_rag,graph_rag --run-id {args.run_id}
python -m experiments.KEO.core.evaluation.metrics
```

## 注意

- 金标 `question_metadata.jsonl` 由 A 的评估集按题干前缀反推（匹配率 100%），非 D 交付原件，报告引用时需注明。
- 本轮未跑五维评分；`evaluations_previous.jsonl` 是 `run_demo_v1` 的旧评分，不能与本轮答案混用。
"""
    with io.open(os.path.join(out, "README.md"), "w", encoding="utf-8") as handle:
        handle.write(readme)

    print(f"已归档到 {out}")
    print(f"  文件 {len(files)} 个，manifest + README 已生成")
    for name, info in files.items():
        print(f"    {name:28} {info['bytes'] / 1024:9.1f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
