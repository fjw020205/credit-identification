"""提示词驱动的章节切分与字段抽取。

系统提示词与长期记忆（skill）从 `deepagent-backend/prompts/` 读取；
只把切分后的文本块送模型，不整份 PDF 入模。
"""

import logging
from functools import lru_cache
from pathlib import Path

from .errors import ApiError
from .llm import LLMClient
from .pages import StoredPage
from .reports import save_report
from .sections import SectionBlock, looks_like_credit_report, split_sections
from .validate import CORE_FIELDS, validate_fields

logger = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "deepagent-backend" / "prompts"
SYSTEM_PROMPT_FILE = PROMPTS_DIR / "credit_report_extract_system_prompt.md"
SKILL_FILE = PROMPTS_DIR / "skill_credit_report_extract.md"

SCHEMA_KEYS = (
    "report_meta",
    "personal_info",
    "credit_summary",
    "credit_details",
    "public_records",
    "query_records",
    "declarations",
)
_LIST_KEYS = {
    "credit_details",
    "public_records",
    "query_records",
    "declarations",
}
_MAX_PROMPT_CHARS = 20000


@lru_cache
def load_prompts() -> tuple[str, str]:
    try:
        system_prompt = SYSTEM_PROMPT_FILE.read_text(encoding="utf-8")
        skill = SKILL_FILE.read_text(encoding="utf-8")
    except OSError as exc:
        logger.error("读取抽取提示词失败：%s", exc)
        raise ApiError("LLM_TIMEOUT", "抽取提示词文件缺失或不可读") from exc
    return system_prompt, skill


def _system_prompt() -> str:
    system_prompt, skill = load_prompts()
    return f"{system_prompt}\n\n---\n\n# 长期记忆与字段标准\n\n{skill}"


def _user_prompt(blocks: list[SectionBlock], page_count: int) -> str:
    header = (
        "请从下面按板块整理的二代征信报告文本中提取字段。\n"
        "要求：\n"
        "1. 严格按 skill 的 Schema 2.0 输出 JSON，顶层键为 "
        "report_meta、personal_info、credit_summary、credit_details、"
        "public_records、query_records、declarations。\n"
        "2. 额外输出 field_evidence，键为：" + "、".join(CORE_FIELDS) + "。\n"
        "3. field_evidence 每项格式："
        '{"value": 规范值, "raw": 原文值, "page": 页码, '
        '"confidence": 0到1, "alternatives": [冲突值]}。\n'
        "4. 页码以每段前的【第 N 页 / 板块】为准；不要编造页码。\n"
        "5. 缺失字段给 null；无法识别为二代征信报告时只返回 "
        '{"error": "invalid_input", "message": "无法识别为二代征信报告"}。\n'
        f"6. 本报告共 {page_count} 页。\n"
        "7. 输出必须简洁：raw 不超过 50 字；credit_details、query_records、"
        "public_records、declarations 各最多 10 条，每条只保留业务字段和 page，"
        "不要输出原文长段；总输出不超过 3000 字，不要重复内容。\n\n"
        "文本：\n"
    )
    parts = [header]
    used = len(header)
    for block in blocks:
        chunk = f"\n【第 {block.page} 页 / {block.section}】\n{block.text}\n"
        if used + len(chunk) > _MAX_PROMPT_CHARS:
            remaining = _MAX_PROMPT_CHARS - used
            if remaining > 100:
                parts.append(chunk[:remaining] + "\n（文本过长已截断）")
            break
        parts.append(chunk)
        used += len(chunk)
    return "".join(parts)


def _normalize_report(data: dict) -> dict:
    report: dict = {}
    for key in SCHEMA_KEYS:
        value = data.get(key)
        if key in _LIST_KEYS:
            report[key] = value if isinstance(value, list) else []
        else:
            report[key] = value if isinstance(value, dict) else {}
    report["report_meta"].setdefault("schema_version", "2.0")
    return report


def _section_summary(blocks: list[SectionBlock]) -> list[dict]:
    seen: dict[str, int] = {}
    for block in blocks:
        seen.setdefault(block.section, block.page)
    return [{"name": name, "page": page} for name, page in seen.items()]


def extract_report(
    client: LLMClient, pages: list[StoredPage]
) -> tuple[dict, dict[str, dict], list[str], list[SectionBlock]]:
    if not looks_like_credit_report(pages):
        raise ApiError("INVALID_INPUT", "无法识别为二代征信报告")

    blocks = split_sections(pages)
    system_prompt = _system_prompt()
    user_prompt = _user_prompt(blocks, len(pages))

    data: dict | None = None
    for attempt in range(2):
        try:
            data = client.complete_json(system_prompt, user_prompt)
            break
        except ApiError as exc:
            if exc.code == "LLM_TIMEOUT" and attempt == 0:
                continue
            raise
    if data is None:
        raise ApiError("LLM_TIMEOUT", "模型未返回结果")
    if data.get("error") == "invalid_input":
        raise ApiError("INVALID_INPUT", "无法识别为二代征信报告")

    evidence = data.get("field_evidence")
    if not isinstance(evidence, dict):
        evidence = {}
    report = _normalize_report(data)
    fields, warnings = validate_fields(evidence, len(pages), report)
    return report, fields, warnings, blocks


def extract_and_store(
    conn,
    job_id: str,
    pages: list[StoredPage],
    client: LLMClient,
    token_budget: int | None = None,
):
    report, fields, warnings, blocks = extract_report(client, pages)
    usage = getattr(client, "last_usage", None)
    if token_budget and usage:
        total = int(usage.get("prompt_tokens") or 0) + int(
            usage.get("completion_tokens") or 0
        )
        if total > token_budget:
            # 只告警不丢结果：结果已校验，超预算属于成本问题
            logger.warning("任务 %s 模型消耗 %d tokens，超出预算 %d", job_id, total, token_budget)
            warnings.append(f"模型消耗 {total} tokens，超出预算 {token_budget}")
    save_report(
        conn,
        job_id,
        schema_version=str(report["report_meta"].get("schema_version") or "2.0"),
        report=report,
        sections=_section_summary(blocks),
        fields=fields,
        warnings=warnings,
        mode="llm",
    )
    return report, fields, warnings
