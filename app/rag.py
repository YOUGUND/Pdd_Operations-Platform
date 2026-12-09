"""方法知识库 RAG：本地 Markdown → 切块 → SQLite FTS → 给 Agent 检索。

不依赖向量库；中文用字级索引，英文保留词级。未建索引时自动从 knowledge/ 灌入。
"""
from __future__ import annotations

import hashlib
import html
import os
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from . import db

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KNOWLEDGE_DIR = os.path.join(BASE_DIR, "knowledge")
CHUNK_SIZE = 700
CHUNK_OVERLAP = 80
DEFAULT_TOP_K = 6

SCHEMA = """
CREATE TABLE IF NOT EXISTS rag_docs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source       TEXT NOT NULL UNIQUE,
    title        TEXT NOT NULL,
    tags         TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL,
    chars        INTEGER NOT NULL DEFAULT 0,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rag_chunks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id       INTEGER NOT NULL REFERENCES rag_docs(id) ON DELETE CASCADE,
    chunk_index  INTEGER NOT NULL,
    heading      TEXT NOT NULL DEFAULT '',
    body         TEXT NOT NULL,
    search_blob  TEXT NOT NULL,
    UNIQUE(doc_id, chunk_index)
);
CREATE INDEX IF NOT EXISTS idx_rag_chunks_doc ON rag_chunks(doc_id);

CREATE VIRTUAL TABLE IF NOT EXISTS rag_chunks_fts USING fts5(
    search_blob,
    body,
    heading,
    content='rag_chunks',
    content_rowid='id',
    tokenize='unicode61'
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().replace(microsecond=0).isoformat()


def ensure_schema() -> None:
    with db.tx() as conn:
        conn.executescript(SCHEMA)


def _cjk_space(text: str) -> str:
    """给 CJK 字之间插空格，让 FTS unicode61 能命中。"""
    out: list[str] = []
    prev_cjk = False
    for ch in text:
        is_cjk = "\u4e00" <= ch <= "\u9fff"
        if is_cjk:
            if out and (prev_cjk or out[-1][-1:].isalnum()):
                out.append(" ")
            out.append(ch)
            prev_cjk = True
        else:
            if prev_cjk and ch.isalnum():
                out.append(" ")
            out.append(ch)
            prev_cjk = False
    return "".join(out)


def _normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _title_from_md(text: str, fallback: str) -> str:
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("# "):
            return s[2:].strip()[:120]
    return fallback


def _tags_from_name(path: str, text: str) -> str:
    name = os.path.basename(path).lower()
    tags: list[str] = []
    mapping = [
        (("搜索", "search"), "搜索"),
        (("场景", "scene"), "场景"),
        (("全站", "全站推广", "roas"), "全站"),
        (("投产", "roi", "目标投产"), "投产"),
        (("止损", "加投", "收投"), "调控"),
        (("测款", "测词", "放量"), "测款"),
        (("定价", "毛利", "保本"), "定价"),
        (("食品",), "食品"),
        (("周节奏", "周一", "周末"), "节奏"),
    ]
    blob = name + "\n" + text[:800]
    for keys, tag in mapping:
        if any(k in blob for k in keys):
            tags.append(tag)
    return ",".join(dict.fromkeys(tags))


def chunk_markdown(text: str) -> list[dict[str, str]]:
    """按标题切段，再按长度滑窗，保留 heading 上下文。"""
    text = _normalize(text)
    if not text:
        return []
    sections: list[tuple[str, str]] = []
    heading = ""
    buf: list[str] = []
    for line in text.splitlines():
        if re.match(r"^#{1,3}\s+", line):
            if buf:
                sections.append((heading, "\n".join(buf).strip()))
            heading = re.sub(r"^#{1,3}\s+", "", line).strip()
            buf = [line]
        else:
            buf.append(line)
    if buf:
        sections.append((heading, "\n".join(buf).strip()))

    chunks: list[dict[str, str]] = []
    for head, body in sections:
        if not body:
            continue
        if len(body) <= CHUNK_SIZE:
            chunks.append({"heading": head, "body": body})
            continue
        start = 0
        while start < len(body):
            end = min(len(body), start + CHUNK_SIZE)
            piece = body[start:end].strip()
            if piece:
                chunks.append({"heading": head, "body": piece})
            if end >= len(body):
                break
            start = max(end - CHUNK_OVERLAP, start + 1)
    return chunks


def _upsert_doc(conn: sqlite3.Connection, source: str, title: str, tags: str,
                content: str) -> tuple[int, bool]:
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    row = conn.execute("SELECT id, content_hash FROM rag_docs WHERE source = ?", (source,)).fetchone()
    if row and row["content_hash"] == content_hash:
        return int(row["id"]), False
    now = _now()
    if row:
        doc_id = int(row["id"])
        conn.execute(
            "UPDATE rag_docs SET title=?, tags=?, content_hash=?, chars=?, updated_at=? WHERE id=?",
            (title, tags, content_hash, len(content), now, doc_id),
        )
        conn.execute("DELETE FROM rag_chunks WHERE doc_id = ?", (doc_id,))
    else:
        cur = conn.execute(
            "INSERT INTO rag_docs(source, title, tags, content_hash, chars, updated_at) "
            "VALUES(?,?,?,?,?,?)",
            (source, title, tags, content_hash, len(content), now),
        )
        doc_id = int(cur.lastrowid)
    chunks = chunk_markdown(content)
    for i, ch in enumerate(chunks):
        blob = _cjk_space(f"{ch['heading']}\n{ch['body']}")
        conn.execute(
            "INSERT INTO rag_chunks(doc_id, chunk_index, heading, body, search_blob) "
            "VALUES(?,?,?,?,?)",
            (doc_id, i, ch["heading"], ch["body"], blob),
        )
    return doc_id, True


def _rebuild_fts(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO rag_chunks_fts(rag_chunks_fts) VALUES('rebuild')")


def ingest_text(source: str, content: str, title: str | None = None,
                tags: str | None = None) -> dict[str, Any]:
    ensure_schema()
    content = _normalize(content)
    if not content:
        return {"ok": False, "error": "空内容", "source": source}
    title = title or _title_from_md(content, os.path.basename(source) or "untitled")
    tags = tags if tags is not None else _tags_from_name(source, content)
    with db.tx() as conn:
        doc_id, changed = _upsert_doc(conn, source, title, tags, content)
        if changed:
            _rebuild_fts(conn)
    n = db.query_one("SELECT COUNT(*) AS n FROM rag_chunks WHERE doc_id = ?", (doc_id,))
    return {
        "ok": True,
        "source": source,
        "doc_id": doc_id,
        "title": title,
        "tags": tags,
        "changed": changed,
        "chunks": int(n["n"]) if n else 0,
    }


def ingest_file(path: str, source: str | None = None) -> dict[str, Any]:
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        return {"ok": False, "error": f"文件不存在：{path}", "source": source or path}
    with open(path, encoding="utf-8") as fh:
        content = fh.read()
    rel = source or os.path.relpath(path, BASE_DIR).replace("\\", "/")
    return ingest_text(rel, content)


def ingest_dir(directory: str | None = None) -> dict[str, Any]:
    directory = directory or KNOWLEDGE_DIR
    ensure_schema()
    if not os.path.isdir(directory):
        return {"ok": False, "error": f"目录不存在：{directory}", "docs": 0, "chunks": 0}
    results = []
    for root, _, files in os.walk(directory):
        for name in sorted(files):
            if not name.lower().endswith((".md", ".txt")):
                continue
            if name.lower() == "readme.md":
                continue
            full = os.path.join(root, name)
            results.append(ingest_file(full))
    changed = sum(1 for r in results if r.get("changed"))
    status = stats()
    return {
        "ok": True,
        "scanned": len(results),
        "changed": changed,
        "docs": status["docs"],
        "chunks": status["chunks"],
        "items": results,
    }


def _html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", raw)
    raw = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", raw)
    raw = re.sub(r"(?is)<br\s*/?>", "\n", raw)
    raw = re.sub(r"(?is)</p>", "\n\n", raw)
    raw = re.sub(r"(?is)</h[1-6]>", "\n\n", raw)
    raw = re.sub(r"(?is)<h([1-6])[^>]*>", lambda m: "\n" + "#" * int(m.group(1)) + " ", raw)
    raw = re.sub(r"(?is)<[^>]+>", " ", raw)
    text = html.unescape(raw)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def ingest_url(url: str, save: bool = True) -> dict[str, Any]:
    """抓取公开网页转文本入库。版权由使用者自行确认。"""
    ensure_schema()
    req = Request(url, headers={"User-Agent": "PddOpsRAG/1.0"})
    try:
        with urlopen(req, timeout=25) as resp:
            raw = resp.read()
            charset = "utf-8"
            ctype = resp.headers.get_content_charset()
            if ctype:
                charset = ctype
            text = raw.decode(charset, errors="ignore")
    except Exception as exc:  # noqa: BLE001 — 对用户回显抓取错误
        return {"ok": False, "error": f"抓取失败：{exc}", "url": url}

    if "<html" in text[:500].lower() or "<!doctype" in text[:200].lower():
        body = _html_to_text(text)
    else:
        body = _normalize(text)
    if len(body) < 80:
        return {"ok": False, "error": "抓取内容过短，可能被反爬或需登录", "url": url}

    host = urlparse(url).netloc.replace(":", "_")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    title = _title_from_md(body, host)
    rel = f"knowledge/imported/{host}_{stamp}.md"
    header = f"# {title}\n\n> 来源：{url}\n> 入库时间：{_now()}\n\n"
    content = header + body
    if save:
        out = os.path.join(BASE_DIR, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(content)
    return ingest_text(rel, content, title=title)


def stats() -> dict[str, Any]:
    ensure_schema()
    docs = db.query_one("SELECT COUNT(*) AS n FROM rag_docs")
    chunks = db.query_one("SELECT COUNT(*) AS n FROM rag_chunks")
    latest = db.query_one("SELECT MAX(updated_at) AS t FROM rag_docs")
    return {
        "docs": int(docs["n"]) if docs else 0,
        "chunks": int(chunks["n"]) if chunks else 0,
        "updated_at": latest["t"] if latest else None,
        "knowledge_dir": KNOWLEDGE_DIR,
    }


def ensure_index(force: bool = False) -> dict[str, Any]:
    ensure_schema()
    st = stats()
    if force or st["chunks"] == 0:
        return ingest_dir(KNOWLEDGE_DIR)
    return {"ok": True, "skipped": True, **st}


def _fts_query(q: str) -> str:
    # 拆成可搜索 token；CJK 单字，英文整词
    tokens: list[str] = []
    for m in re.finditer(r"[\u4e00-\u9fff]|[A-Za-z0-9_]{2,}", q):
        tokens.append(m.group(0))
    # 去重保序，最多 24 个，避免查询过长
    seen: set[str] = set()
    clean: list[str] = []
    for t in tokens:
        if t in seen:
            continue
        seen.add(t)
        clean.append(t)
        if len(clean) >= 24:
            break
    if not clean:
        return ""
    return " OR ".join(f'"{t}"' for t in clean)


def _keyword_score(query: str, body: str) -> float:
    q = query.lower()
    b = body.lower()
    score = 0.0
    for m in re.finditer(r"[\u4e00-\u9fff]{2,}|[a-z0-9_]{3,}", q):
        tok = m.group(0)
        if tok in b:
            score += 1.0 + min(b.count(tok), 3) * 0.15
    return score


def retrieve(query: str, top_k: int = DEFAULT_TOP_K,
             tags: str | None = None) -> list[dict[str, Any]]:
    ensure_schema()
    ensure_index()
    query = (query or "").strip()
    if not query:
        return []
    top_k = max(1, min(int(top_k or DEFAULT_TOP_K), 12))
    fts_q = _fts_query(query)
    rows: list[sqlite3.Row] = []
    if fts_q:
        try:
            rows = db.query(
                "SELECT c.id, c.doc_id, c.heading, c.body, d.title, d.source, d.tags, "
                "bm25(rag_chunks_fts) AS rank "
                "FROM rag_chunks_fts f "
                "JOIN rag_chunks c ON c.id = f.rowid "
                "JOIN rag_docs d ON d.id = c.doc_id "
                "WHERE rag_chunks_fts MATCH ? "
                "ORDER BY rank LIMIT ?",
                (fts_q, top_k * 3),
            )
        except sqlite3.OperationalError:
            rows = []

    scored: list[dict[str, Any]] = []
    seen: set[int] = set()
    for r in rows:
        sid = int(r["id"])
        seen.add(sid)
        if tags:
            doc_tags = (r["tags"] or "").split(",")
            want = {t.strip() for t in tags.split(",") if t.strip()}
            if want and not (want & set(doc_tags)):
                continue
        # bm25 越小越好；转成正分
        bm = float(r["rank"] or 0)
        score = max(0.0, 12.0 - bm) + _keyword_score(query, r["body"] or "")
        scored.append({
            "id": sid,
            "doc_id": int(r["doc_id"]),
            "title": r["title"],
            "source": r["source"],
            "heading": r["heading"],
            "body": r["body"],
            "tags": r["tags"],
            "score": round(score, 3),
        })

    # FTS 没命中时退回全库关键词扫描
    if not scored:
        all_rows = db.query(
            "SELECT c.id, c.doc_id, c.heading, c.body, d.title, d.source, d.tags "
            "FROM rag_chunks c JOIN rag_docs d ON d.id = c.doc_id"
        )
        for r in all_rows:
            s = _keyword_score(query, f"{r['title']}\n{r['heading']}\n{r['body']}")
            if s <= 0:
                continue
            scored.append({
                "id": int(r["id"]),
                "doc_id": int(r["doc_id"]),
                "title": r["title"],
                "source": r["source"],
                "heading": r["heading"],
                "body": r["body"],
                "tags": r["tags"],
                "score": round(s, 3),
            })

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:top_k]


def format_context(hits: list[dict[str, Any]], max_chars: int = 4500) -> str:
    if not hits:
        return ""
    parts: list[str] = []
    used = 0
    for i, h in enumerate(hits, 1):
        block = (
            f"[{i}] 《{h.get('title') or ''}》"
            f"{(' / ' + h['heading']) if h.get('heading') else ''}\n"
            f"{h.get('body') or ''}\n"
            f"（来源：{h.get('source')}）"
        )
        if used + len(block) > max_chars and parts:
            break
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts)


def query_for_board(board: dict | None) -> str:
    """根据今日投产板拼检索问句。"""
    board = board or {}
    counts = board.get("counts") or {}
    bits = ["拼多多推广 目标投产比 调控"]
    if counts.get("tighten"):
        bits.append("亏损先收 提高目标投产 止损")
    if counts.get("scale"):
        bits.append("爆款加投 降低目标投产 放量")
    if counts.get("drop"):
        bits.append("掉量 先观察 搜索场景")
    if counts.get("hold"):
        bits.append("爆款先守 稳定投放")
    panels = board.get("store_panels") or []
    for p in panels[:2]:
        roi = p.get("roi") or {}
        if roi.get("search") is not None or roi.get("scene") is not None:
            bits.append("多多搜索 多多场景 分流")
            break
    # 周几节奏
    as_of = board.get("as_of")
    if as_of:
        try:
            wd = datetime.fromisoformat(as_of).weekday()
            week = ["周一清亏损", "周二小步加投", "周三调控", "周四放量观察",
                    "周五微调", "周末少动", "周末少动"]
            bits.append(week[wd])
        except ValueError:
            pass
    return " ".join(bits)


def retrieve_for_advice(board: dict | None = None, extra_query: str = "",
                        top_k: int = DEFAULT_TOP_K) -> list[dict[str, Any]]:
    q = query_for_board(board)
    if extra_query:
        q = f"{q} {extra_query}"
    return retrieve(q, top_k=top_k)


def list_docs() -> list[dict[str, Any]]:
    ensure_schema()
    rows = db.query(
        "SELECT d.id, d.source, d.title, d.tags, d.chars, d.updated_at, "
        "(SELECT COUNT(*) FROM rag_chunks c WHERE c.doc_id = d.id) AS chunks "
        "FROM rag_docs d ORDER BY d.id"
    )
    return [dict(r) for r in rows]
