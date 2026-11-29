"""把索引进度渲染成一个会自动刷新的 HTML 页面，供浏览器查看。

产物：experiments/KEO/output/进度.html
页面每 60 秒重载一次；由一个后台循环周期性重跑本脚本刷新数据。

进度取自 Neo4j 的 `KEOEntity.synced_fingerprint`（已同步标记），
不读 Chroma——索引进程写入期间 Chroma 会报 HNSW 段加载失败，读不到数。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, REPO)

from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(REPO, ".env"))

from neo4j import GraphDatabase  # noqa: E402

OUT = os.path.join(REPO, "experiments", "KEO", "output", "进度.html")
REFRESH_SECONDS = 60
TARGETS = [
    ("主库（全量 49,289 案）", "neo4j"),
    ("沙盒（1,000 案）", "keosmoke"),
]


def collect(database: str) -> tuple[int, int, str, str]:
    """返回 (已同步, 总数, 状态, 错误说明)。"""
    try:
        driver = GraphDatabase.driver(
            os.getenv("KEO_NEO4J_URI"),
            auth=(os.getenv("KEO_NEO4J_USER"), os.getenv("KEO_NEO4J_PASSWORD")),
        )
    except Exception as exc:  # noqa: BLE001
        return 0, 0, "未知", f"Neo4j 连接失败：{type(exc).__name__}"
    try:
        with driver.session(database=database) as session:
            total = session.run(
                "MATCH (e:KEOEntity) RETURN count(e) AS c").single()["c"]
            synced = session.run(
                "MATCH (e:KEOEntity) WHERE e.synced_fingerprint IS NOT NULL "
                "RETURN count(e) AS c").single()["c"]
            row = session.run(
                "MATCH (k:KEOKnowledgeBase) RETURN k.status AS st").single()
            status = row["st"] if row else "missing"
        return synced, total, status, ""
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        detail = "数据库不存在" if "DatabaseNotFound" in str(exc) else str(exc)[:60]
        return 0, 0, "不可用", f"{name}：{detail}"
    finally:
        try:
            driver.close()
        except Exception:
            pass


def render() -> str:
    cards = []
    for label, database in TARGETS:
        synced, total, status, err = collect(database)
        pct = (synced / total * 100) if total else 0.0
        color = {"ready": "#2e7d32", "error": "#c62828"}.get(status, "#1565c0")
        note = f'<div class="err">{err}</div>' if err else ""
        cards.append(f"""
        <div class="card">
          <div class="title">{label}</div>
          <div class="bar"><div class="fill" style="width:{pct:.1f}%"></div></div>
          <div class="num">{synced:,} / {total:,} 个实体　<b>{pct:.1f}%</b></div>
          <div class="status" style="color:{color}">状态：{status}</div>
          {note}
        </div>""")

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="refresh" content="{REFRESH_SECONDS}">
<title>KEO 索引进度</title>
<style>
 body{{font-family:"Microsoft YaHei",sans-serif;background:#f5f6f8;margin:0;padding:28px;color:#222}}
 h1{{font-size:20px;margin:0 0 6px}} .time{{color:#666;font-size:13px;margin-bottom:18px}}
 .card{{background:#fff;border-radius:10px;padding:18px 20px;margin-bottom:14px;box-shadow:0 1px 4px rgba(0,0,0,.08)}}
 .title{{font-size:15px;font-weight:600;margin-bottom:10px}}
 .bar{{height:16px;background:#e6e9ef;border-radius:8px;overflow:hidden}}
 .fill{{height:100%;background:linear-gradient(90deg,#42a5f5,#1e88e5);transition:width .4s}}
 .num{{margin-top:8px;font-size:14px}} .status{{margin-top:4px;font-size:13px}}
 .err{{margin-top:6px;font-size:12px;color:#c62828}}
 .tip{{color:#888;font-size:12px;margin-top:16px}}
</style></head><body>
<h1>KEO 节点向量化进度</h1>
<div class="time">更新时间：{datetime.now():%Y-%m-%d %H:%M:%S}（每 {REFRESH_SECONDS} 秒自动刷新）</div>
{''.join(cards)}
<div class="tip">状态 ready 表示该库可检索；主库完成后才能跑 graph_rag 的 203 题。</div>
</body></html>"""


def main() -> int:
    try:
        html = render()
    except Exception as exc:  # noqa: BLE001
        html = f"<html><body><h1>渲染失败</h1><pre>{exc}</pre></body></html>"
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(html)
    os.replace(tmp, OUT)
    # 额外写一份 ASCII 文件名，便于直接敲 URL 或在命令行打开
    mirror = os.path.join(os.path.dirname(OUT), "progress.html")
    try:
        with open(mirror + ".tmp", "w", encoding="utf-8") as handle:
            handle.write(html)
        os.replace(mirror + ".tmp", mirror)
    except Exception:
        pass
    print(f"{datetime.now():%H:%M:%S} 已更新 {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
