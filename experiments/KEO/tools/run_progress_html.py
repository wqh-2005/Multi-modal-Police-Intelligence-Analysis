"""长任务进度看板：读取某次运行的 checkpoint.jsonl，生成自动刷新的 HTML。

适用对象：run_experiment 产出的 <run_id>/ 目录（含 checkpoint.jsonl 与 manifest.json）。
每 60 秒刷新一次；速率与 ETA 通过上一次采样计算（状态存在同目录 .progress_state.json）。

用法：
    # 生成一次
    .\\.venv\\Scripts\\python.exe experiments\\KEO\\tools\\run_progress_html.py --run-dir <dir>
    # 常驻刷新（建议后台跑）
    while ($true) { python ...run_progress_html.py --run-dir <dir>; Start-Sleep 60 }
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
from collections import Counter
from datetime import datetime

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
REFRESH = 60


def read_jsonl(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with io.open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def render(run_dir: str, total_per_method: int) -> tuple[str, dict]:
    checkpoint = read_jsonl(os.path.join(run_dir, "checkpoint.jsonl"))
    manifest_path = os.path.join(run_dir, "manifest.json")
    manifest = {}
    if os.path.exists(manifest_path):
        manifest = json.loads(io.open(manifest_path, encoding="utf-8").read())

    methods = manifest.get("methods") or sorted({r.get("method") for r in checkpoint if r.get("method")})
    questions = manifest.get("question_count") or manifest.get("questions") or 0
    total = total_per_method * len(methods) if methods else total_per_method

    done = Counter()
    failed = Counter()
    by_method = Counter()
    for row in checkpoint:
        method = row.get("method")
        by_method[method] += 1
        if row.get("status") == "ok":
            done[method] += 1
        else:
            failed[method] += 1

    # 速率：与上次采样对比
    state_path = os.path.join(run_dir, ".progress_state.json")
    now = datetime.now().timestamp()
    previous = {}
    if os.path.exists(state_path):
        try:
            previous = json.loads(io.open(state_path, encoding="utf-8").read())
        except Exception:
            previous = {}
    processed = len(checkpoint)
    rate = 0.0
    if previous.get("ts"):
        delta_t = now - previous["ts"]
        delta_n = processed - previous.get("processed", 0)
        if delta_t > 5 and delta_n >= 0:
            rate = delta_n / delta_t
    with io.open(state_path, "w", encoding="utf-8") as handle:
        json.dump({"ts": now, "processed": processed}, handle)

    remaining = max(total - processed, 0)
    eta_min = remaining / rate / 60 if rate > 0.01 else None

    rows = []
    for method in methods:
        expect = total_per_method
        got = by_method.get(method, 0)
        ok = done.get(method, 0)
        bad = failed.get(method, 0)
        pct = got / expect * 100 if expect else 0
        color = "#2e7d32" if got >= expect else "#1565c0"
        rows.append(f"""
        <tr>
          <td class="m">{method}</td>
          <td><div class="bar"><div class="fill" style="width:{pct:.1f}%"></div></div></td>
          <td>{got:,} / {expect:,}</td>
          <td style="color:{color}"><b>{pct:.1f}%</b></td>
          <td>{ok:,}</td>
          <td>{bad:,}</td>
        </tr>""")

    overall = processed / total * 100 if total else 0
    eta_text = f"约 {eta_min:.0f} 分钟" if eta_min is not None else "测速中…"
    model = (manifest.get("model_id") or manifest.get("models") or "")
    if isinstance(model, dict):
        model = model.get("answer", "")

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="refresh" content="{REFRESH}">
<title>进度看板 {os.path.basename(run_dir)}</title>
<style>
 body{{font-family:"Microsoft YaHei",sans-serif;background:#f5f6f8;margin:0;padding:26px;color:#222}}
 h1{{font-size:19px;margin:0 0 4px}} .sub{{color:#666;font-size:13px;margin-bottom:16px}}
 .card{{background:#fff;border-radius:10px;padding:18px 20px;box-shadow:0 1px 4px rgba(0,0,0,.08)}}
 table{{width:100%;border-collapse:collapse;font-size:14px}}
 th,td{{padding:9px 8px;text-align:left;border-bottom:1px solid #eef1f5}}
 th{{color:#555;font-weight:600;font-size:13px}} td.m{{font-weight:600}}
 .bar{{height:14px;background:#e6e9ef;border-radius:7px;overflow:hidden;min-width:160px}}
 .fill{{height:100%;background:linear-gradient(90deg,#42a5f5,#1e88e5)}}
 .big{{font-size:15px;margin:6px 0 14px}} .big b{{font-size:22px;color:#1e88e5}}
 .tip{{color:#888;font-size:12px;margin-top:14px}}
</style></head><body>
<h1>进度看板：{os.path.basename(run_dir)}</h1>
<div class="sub">更新时间 {datetime.now():%Y-%m-%d %H:%M:%S}（每 {REFRESH} 秒自动刷新）　模型 {model}</div>
<div class="card">
  <div class="big">总体 {processed:,} / {total:,} 条　<b>{overall:.1f}%</b>　速率 {rate:.2f} 条/秒　预计剩余 {eta_text}</div>
  <table>
    <tr><th>方法</th><th>进度</th><th>已落盘</th><th>完成度</th><th>成功</th><th>失败</th></tr>
    {''.join(rows)}
  </table>
</div>
<div class="tip">数据源：{run_dir}\\checkpoint.jsonl（逐条落盘）。中断后用原命令加 --resume 继续。</div>
</body></html>"""
    return html, {"processed": processed, "total": total, "rate": rate, "eta_min": eta_min}


def main() -> int:
    parser = argparse.ArgumentParser(description="长任务进度看板")
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--per-method", type=int, default=0, help="每个方法的题目数，默认读 manifest")
    args = parser.parse_args()

    run_dir = os.path.abspath(args.run_dir)
    per_method = args.per_method
    if not per_method:
        manifest_path = os.path.join(run_dir, "manifest.json")
        if os.path.exists(manifest_path):
            manifest = json.loads(io.open(manifest_path, encoding="utf-8").read())
            for key in ("question_count", "questions", "limit"):
                value = manifest.get(key)
                if isinstance(value, int) and value > 0:
                    per_method = value
                    break
        per_method = per_method or 1000

    html, stats = render(run_dir, per_method)
    out = os.path.join(run_dir, "progress.html")
    tmp = out + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as handle:
        handle.write(html)
    os.replace(tmp, out)
    print(f"{datetime.now():%H:%M:%S} {stats['processed']}/{stats['total']} "
          f"({stats['processed']/stats['total']*100:.1f}%)  速率 {stats['rate']:.2f}/s  -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
