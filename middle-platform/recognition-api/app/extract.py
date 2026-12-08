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
    "recovery_records",
    "guarantee_records",
    "public_records",
    "query_records",
    "declarations",
    "glossary",
)
_LIST_KEYS = {
    "credit_details",
    "recovery_records",
    "guarantee_records",
    "public_records",
    "query_records",
    "declarations",
    "glossary",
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


SCHEMA_RULE = (
    "严格按 skill 的 Schema 2.2 输出 JSON，顶层键为 "
    "report_meta、personal_info、credit_summary、credit_details、"
    "recovery_records、guarantee_records、public_records、"
    "query_records、declarations、glossary。"
)

EVIDENCE_RULE = (
    "额外输出 field_evidence，键必须且只能是这 10 个："
    + "、".join(CORE_FIELDS)
    + "。每项格式："
    '{"value": 规范值, "raw": 原文值, "page": 页码, '
    '"confidence": 0到1, "alternatives": [冲突值]}。'
    "10 个键一个都不能省；确实找不到的写 "
    '{"value": null, "raw": null, "page": null, "confidence": 0}。'
)

DETAIL_RULE = (
    "明细必须完整：credit_details、recovery_records、guarantee_records、"
    "public_records、query_records、declarations、glossary 有多少条就输出多少条，"
    "不得省略、截断或合并；每条只保留业务字段和 page，不要输出原文长段；"
    "raw 不超过 50 字。overdue_periods 按 repayment_status_raw 判断："
    "最近一期为数字 n 记 n，为 N 记 0，为 C/G 记 0，判断不了给 null；"
    "币种按原文标注（如“人民币元”“美元”），外币额度不做汇率换算，保留原币种金额。"
)


def _user_prompt(blocks: list[SectionBlock], page_count: int) -> str:
    header = (
        "请从下面按板块整理的二代征信报告文本中提取字段。\n"
        "要求：\n"
        "1. " + SCHEMA_RULE + "\n"
        "2. " + EVIDENCE_RULE + "\n"
        "3. 页码以每段前的【第 N 页 / 板块】为准；不要编造页码。\n"
        "4. 缺失字段给 null；无法识别为二代征信报告时只返回 "
        '{"error": "invalid_input", "message": "无法识别为二代征信报告"}。\n'
        f"5. 本报告共 {page_count} 页。\n"
        "6. " + DETAIL_RULE + "\n"
        "7. 分类不要混：贷款/贷记卡/准贷记卡账户放 credit_details；"
        "“（一）被追偿信息”（资产处置、代偿债务）放 recovery_records；"
        "“有相关还款责任的企业借款/担保责任”放 guarantee_records。\n"
        "8. credit_details 每个账户按 skill 字段词典补齐：账户标识、币种、授信额度、"
        "共享授信额度、余额、本月应还、账户状态、开户/到期日期、还款方式、担保方式、"
        "五级分类、逾期期数、逾期金额、特殊交易；`repayment_status_raw` 按原文从左到右"
        "照录还款状态（含 `N/1-7/C/G/#/*` 及多段，不得截断、改写），原文没有的字段给 null。\n\n"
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
    report["report_meta"].setdefault("schema_version", "2.2")
    return report


def _section_summary(blocks: list[SectionBlock]) -> list[dict]:
    seen: dict[str, int] = {}
    for block in blocks:
        seen.setdefault(block.section, block.page)
    return [{"name": name, "page": page} for name, page in seen.items()]


def _finalize(
    client: LLMClient, system_prompt: str, user_prompt: str, page_count: int
) -> tuple[dict, dict[str, dict], list[str]]:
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
    fields, warnings = validate_fields(evidence, page_count, report)
    return report, fields, warnings


def extract_report(
    client: LLMClient, pages: list[StoredPage]
) -> tuple[dict, dict[str, dict], list[str], list[SectionBlock]]:
    if not looks_like_credit_report(pages):
        raise ApiError("INVALID_INPUT", "无法识别为二代征信报告")

    blocks = split_sections(pages)
    report, fields, warnings = _finalize(
        client, _system_prompt(), _user_prompt(blocks, len(pages)), len(pages)
    )
    return report, fields, warnings, blocks


def extract_report_from_context(
    client: LLMClient, context: str, page_count: int
) -> tuple[dict, dict[str, dict], list[str]]:
    """从向量库检索出的片段抽取；片段未覆盖的字段必须为 null，不得猜测。"""
    if len(context.strip()) < 500:
        raise ApiError("NO_CONTENT", "向量库检索结果为空，无法抽取")
    user_prompt = (
        "以下是从本项目向量库检索出的报告片段（标注了页码）。\n"
        "要求：\n"
        "1. " + SCHEMA_RULE + "\n"
        "2. " + EVIDENCE_RULE + "\n"
        "3. 只依据这些片段抽取；片段没有覆盖的字段给 null，不要用常识或猜测补齐。\n"
        f"4. 本报告共 {page_count} 页；页码以片段标注的【第 N 页】为准，不要编造页码。\n"
        "5. " + DETAIL_RULE + "\n"
        "6. 术语/还款状态说明按“符号 + 释义”成对输出，definition 不超过 60 字，"
        "不要把单个符号拆成多条；同一符号只出现一次，不得出现重复键。\n\n"
        + context
    )
    return _finalize(client, _system_prompt(), user_prompt, page_count)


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
