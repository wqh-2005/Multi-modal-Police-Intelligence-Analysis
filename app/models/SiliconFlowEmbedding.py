import os
import json
from typing import List, Dict, Optional
from pathlib import Path
from dotenv import load_dotenv
from pprint import pprint
from langchain_chroma import Chroma
from langchain_openai import OpenAIEmbeddings
from langchain_core.documents import Document
from typing import List, Dict, Optional, Any
from langchain_core.embeddings import Embeddings
from openai import BadRequestError, OpenAI
from openai import APIConnectionError
import httpx
import time
import hashlib

class SiliconFlowEmbedding(Embeddings):
    def __init__(self, api_key: str, base_url: str, model: str):
        # trust_env=False：忽略 Windows 系统代理。国内接口被代理绕行时会中途
        # 报 TLS 中断（EOF occurred in violation of protocol），长任务整段失败。
        self.client = OpenAI(
            api_key=api_key,
            base_url=base_url,
            http_client=httpx.Client(trust_env=False, timeout=240.0),
            max_retries=3,
        )
        self.model = model
        self._max_chars = 1200
        self._journal = None
        self._journal_path = None
        self._init_journal()

    # ------------------------------------------------------------------ 持久化缓存
    def _init_journal(self) -> None:
        """可选的向量缓存（SQLite）。

        设置环境变量 KEO_EMBED_JOURNAL=<路径> 后启用：每条文本的向量按
        文本哈希落盘，重跑时直接命中、不再调用接口。目的只有一个——长任务
        被关机打断后，不必从零重算。默认关闭，不影响其他调用方。
        """
        path = os.getenv("KEO_EMBED_JOURNAL")
        if not path:
            return
        try:
            import sqlite3
            import threading
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            # node_index 在 asyncio.to_thread 的工作线程里调用，连接必须允许跨线程复用
            self._lock = threading.Lock()
            con = sqlite3.connect(path, timeout=30, check_same_thread=False)
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=NORMAL")
            con.execute(
                "CREATE TABLE IF NOT EXISTS emb ("
                "  h TEXT PRIMARY KEY,"
                "  model TEXT NOT NULL,"
                "  dim INTEGER NOT NULL,"
                "  vec BLOB NOT NULL"
                ")"
            )
            con.commit()
            self._journal = con
            self._journal_path = path
        except Exception:
            self._journal = None

    def _journal_get(self, text: str) -> List[float] | None:
        if self._journal is None:
            return None
        import struct
        key = hashlib.sha256(f"{self.model}\x00{text}".encode("utf-8")).hexdigest()
        with self._lock:
            row = self._journal.execute(
                "SELECT dim, vec FROM emb WHERE h = ?", (key,)).fetchone()
        if not row:
            return None
        dim, blob = row
        return list(struct.unpack(f"<{dim}f", blob))

    def _journal_put(self, pairs) -> None:
        if self._journal is None or not pairs:
            return
        import struct
        rows = []
        for text, vec in pairs:
            key = hashlib.sha256(f"{self.model}\x00{text}".encode("utf-8")).hexdigest()
            rows.append((key, self.model, len(vec), struct.pack(f"<{len(vec)}f", *vec)))
        try:
            with self._lock:
                self._journal.executemany(
                    "INSERT OR REPLACE INTO emb (h, model, dim, vec) VALUES (?,?,?,?)", rows)
                self._journal.commit()
        except Exception:
            pass

    def journal_size(self) -> int:
        if self._journal is None:
            return 0
        try:
            return self._journal.execute("SELECT count(*) FROM emb").fetchone()[0]
        except Exception:
            return 0

    def embed_query(self, text: str) -> List[float]:
        """单条文本向量化（检索query使用）"""
        return self._embed([text])[0]

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        """批量文档向量化（入库add_documents使用）"""
        return self._embed(list(texts))

    # ------------------------------------------------------------------
    def _embed(self, texts: List[str], attempt: int = 1) -> List[List[float]]:
        """带兜底的批量向量化。

        接口返回 400 时对半拆分重试；连接失败退避重试。单条仍失败时，
        先尝试把空文本替换为「未知」，再尝试截断，最后抛出可定位的错误。
        调用方（如 KEO 的 node_index）一次 400 就会整段中断，这里必须挡住。
        """
        if not texts:
            return []

        # 命中持久化缓存的部分直接复用，只有未命中的才真正请求接口
        cached: dict[int, List[float]] = {}
        misses: list[tuple[int, str]] = []
        if self._journal is not None:
            for index, text in enumerate(texts):
                hit = self._journal_get(text)
                if hit is not None:
                    cached[index] = hit
                else:
                    misses.append((index, text))
            if not misses:
                return [cached[i] for i in range(len(texts))]
            if cached:
                computed = self._embed([t for _, t in misses])
                for (index, _), vec in zip(misses, computed):
                    cached[index] = vec
                return [cached[i] for i in range(len(texts))]

        try:
            response = self.client.embeddings.create(
                model=self.model,
                input=texts,
                encoding_format="float",
            )
        except APIConnectionError as exc:
            if attempt >= 3:
                raise
            time.sleep(2 ** attempt)
            return self._embed(texts, attempt + 1)
        except BadRequestError as exc:
            if len(texts) > 1:
                middle = len(texts) // 2
                return self._embed(texts[:middle]) + self._embed(texts[middle:])
            text = texts[0]
            if not str(text).strip():
                return self._embed(["未知"])
            trimmed = str(text)[: self._max_chars]
            if len(trimmed) < len(str(text)):
                return self._embed([trimmed])
            raise RuntimeError(
                f"embedding 被拒且无法再拆分：长度 {len(str(text))} 字符，"
                f"内容前 80 字：{str(text)[:80]!r}。原始错误：{exc}"
            ) from exc

        # 按返回索引对齐向量
        sorted_data = sorted(response.data, key=lambda x: x.index)
        vectors = [item.embedding for item in sorted_data]
        if self._journal is not None:
            self._journal_put(list(zip(texts, vectors)))
        return vectors


