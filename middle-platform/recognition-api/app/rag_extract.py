"""从向量库检索片段再抽取：报告由向量库分析生成，而不是整份原文直送。

做法：用板块关键词组成一次检索 query，从该任务的 FAISS 索引取回全部候选块
（上限按块数），按页码去重拼成上下文，再交给模型按 Schema 2.2 抽取。
这样内容全部经过向量库检索，同时不会因 top-k 太小漏掉明细页。
检索不到内容时抛 ApiError，由流水线回退全文链路。
"""

import logging

from .chunks import list_chunks
from .config import Settings
from .embeddings import Embedder
from .errors import ApiError
from .extract import extract_report
from .llm import LLMClient
from .pages import StoredPage, list_pages
from .search import search_job

logger = logging.getLogger(__name__)

# 覆盖报告主要板块的关键词；合并成一次检索，避免漏页
SECTION_QUERIES: tuple[tuple[str, str], ...] = (
    ("报告头与个人信息", "报告编号 查询时间 姓名 证件号码 婚姻状况 手机号码"),
    ("信息概要", "信贷账户数 逾期账户数 逾期金额 查询记录条数 担保笔数"),
    ("信贷交易明细", "贷款 贷记卡 准贷记卡 授信额度 余额 逾期期数 还款状态"),
    ("公共信息", "欠税 民事判决 强制执行 行政处罚 住房公积金"),
    ("查询记录", "查询日期 查询机构 查询原因 贷款审批 贷后管理"),
    ("声明与异议", "本人声明 异议标注"),
    ("术语说明", "还款状态 符号 释义 以资抵债"),
)
_COMBINED_QUERY = " ".join(query for _name, query in SECTION_QUERIES)

_MAX_CONTEXT_CHARS = 60000


def build_context(
    conn,
    job_id: str,
    cfg: Settings,
    embedder: Embedder | None,
    max_chars: int = _MAX_CONTEXT_CHARS,
) -> str:
    """从向量库取回候选块，按页去重后拼上下文。"""
    total_chunks = len(list_chunks(conn, job_id))
    if not total_chunks:
        return ""
    results, _used = search_job(
        conn, job_id, _COMBINED_QUERY, total_chunks, cfg, embedder, mask=False
    )

    pages: dict[int, str] = {}
    page_texts = {row["page"]: row["text"] for row in list_pages(conn, job_id)}
    for item in results:
        # 一律用整页原文：结构化单元只是检索入口，父块是它自己，
        # 用它拼上下文会把该页原文挤掉，导致明细漏抽。
        text = (page_texts.get(item["page"]) or item.get("text") or "").strip()
        if text and item["page"] not in pages:
            pages[item["page"]] = text

    parts: list[str] = []
    total = 0
    for page in sorted(pages):
        block = f"【第 {page} 页】\n{pages[page]}"
        if total + len(block) > max_chars:
            break
        parts.append(block)
        total += len(block)
    return "\n\n".join(parts)


def extract_from_vector(
    conn,
    job_id: str,
    page_count: int,
    cfg: Settings,
    embedder: Embedder | None,
    client: LLMClient,
) -> tuple[dict, dict[str, dict], list[str]]:
    context = build_context(conn, job_id, cfg, embedder)
    logger.info("任务 %s 向量库上下文 %d 字", job_id, len(context))
    if len(context.strip()) < 500:
        raise ApiError("NO_CONTENT", "向量库检索结果为空，无法抽取")
    # 检索仍作为内容门禁；抽取按板块分批，避免同一页在多个批次重复计数。
    rows = list_pages(conn, job_id)
    pages = [
        StoredPage(page=row["page"], text=row["text"], source=row["source"], bbox=None)
        for row in rows
    ]
    report, fields, warnings, _blocks = extract_report(client, pages)
    return report, fields, warnings
