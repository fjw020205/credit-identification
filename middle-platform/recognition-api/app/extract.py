"""提示词驱动的章节切分与字段抽取。

系统提示词与长期记忆（skill）从 `deepagent-backend/prompts/` 读取；
只把切分后的文本块送模型，不整份 PDF 入模。
"""

import json
import logging
import re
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
# 单次模型调用的最大输入字符数；超过后按页分批，避免 completion 撞 8192 上限
# 超过这个总字符数才分批；小报告保持单次调用
_MAX_CALL_CHARS = 8000
# 分批时单批输入上限
_BATCH_CALL_CHARS = 9000

_HEADER_SECTIONS = {"报告头", "个人基本信息", "信息概要"}
_DETAIL_SECTIONS = {"信贷交易信息明细"}
_OTHER_SECTIONS = {"公共信息明细", "查询记录", "声明与异议"}
_GLOSSARY_SECTIONS = {"术语与说明"}
_CONTEXT_PAGE_RE = re.compile(r"【第\s*(\d+)\s*页】")
# “本人声明”“异议标注”常作为账户表格里的单元格出现，靠板块标题会漏；单独按关键词抓片段
_DECLARATION_KEYWORDS = ("本人声明", "异议标注")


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


class _PromptStats:
    """记录提示词构建覆盖了哪些页、哪些页被截断，用于截断告警。"""

    def __init__(self) -> None:
        self.covered: set[int] = set()
        self.truncated: set[int] = set()


def _user_prompt(
    blocks: list[SectionBlock],
    page_count: int,
    part: int = 1,
    total: int = 1,
    keys: tuple[str, ...] | None = None,
    stats: _PromptStats | None = None,
) -> str:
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
        "照录还款状态（含 `N/1-7/C/G/#/*` 及多段，不得截断、改写），原文没有的字段给 null。\n"
        "9. 担保明细只输出到 `guarantee_records`；带账户标识、授信额度、月还款额的信贷账户"
        "不得写入担保记录，反之亦然。\n"
    )
    if total > 1:
        header += (
            f"10. 本报告分 {total} 批抽取，这是第 {part} 批：只依据本批文本输出；"
            "未出现的明细不要编造，未出现的顶层键给空对象或空数组。\n"
        )
    if keys:
        header += (
            "11. 本批只输出这些顶层键："
            + "、".join(f"`{key}`" for key in keys)
            + "；其余顶层键给空对象或空数组，但 `field_evidence` 仍需按格式输出。\n"
        )
    if keys and "glossary" in keys:
        header += (
            "12. glossary 每个符号只输出一条，term 只写符号本身（如 `1`、`N`、`*`），"
            "definition 取原文最先出现的释义；不要按账户类型把同一符号拆成多条重复输出。\n"
        )
    if keys and "credit_summary" in keys:
        header += (
            "13. overdue_account_count 取“逾期（透支）信息汇总”各类账户数之和；"
            "overdue_amount 取该表各类账户“单月最高逾期/透支总额”之和。\n"
        )
    header += "\n文本：\n"
    parts = [header]
    used = len(header)
    for block in blocks:
        chunk = f"\n【第 {block.page} 页 / {block.section}】\n{block.text}\n"
        if used + len(chunk) > _MAX_PROMPT_CHARS:
            remaining = _MAX_PROMPT_CHARS - used
            if remaining > 100:
                parts.append(chunk[:remaining] + "\n（文本过长已截断）")
                if stats is not None:
                    stats.covered.add(block.page)
            if stats is not None:
                stats.truncated.add(block.page)
            break
        parts.append(chunk)
        used += len(chunk)
        if stats is not None:
            stats.covered.add(block.page)
    return "".join(parts)


def _page_label(pages: list[int]) -> str:
    return "、".join(str(page) for page in pages)


def _apply_coverage(
    report: dict, page_numbers: set[int], stats: _PromptStats
) -> list[str]:
    """把覆盖情况写进 report_meta，并返回给用户看的截断/漏页告警。

    截断是静默失败的高发点：不显式告诉用户，只会得到一份"少了几页"的结果。
    """
    truncated = sorted(stats.truncated)
    missing = sorted(page_numbers - stats.covered)
    meta = report.setdefault("report_meta", {})
    meta["pages_truncated"] = truncated
    meta["missing_pages"] = missing
    notices: list[str] = []
    if truncated:
        notices.append(
            f"第 {_page_label(truncated)} 页文本超长被截断，这些页的明细可能缺失，请人工复核"
        )
    if missing:
        notices.append(
            f"第 {_page_label(missing)} 页未进入抽取上下文，结果不含这些页内容"
        )
    return notices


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


def _split_oversized_block(
    block: SectionBlock, max_chars: int
) -> list[SectionBlock]:
    """单页文本本身超过上限时按行再切，页码不变；极端长行硬切。"""
    if len(block.text) <= max_chars:
        return [block]
    pieces: list[SectionBlock] = []
    lines = block.text.splitlines(keepends=True)
    buffer = ""
    for line in lines:
        while len(line) > max_chars:
            if buffer:
                pieces.append(SectionBlock(block.section, block.page, buffer))
                buffer = ""
            pieces.append(SectionBlock(block.section, block.page, line[:max_chars]))
            line = line[max_chars:]
        if buffer and len(buffer) + len(line) > max_chars:
            pieces.append(SectionBlock(block.section, block.page, buffer))
            buffer = ""
        buffer += line
    if buffer:
        pieces.append(SectionBlock(block.section, block.page, buffer))
    return pieces


def _chunk_section_blocks(
    blocks: list[SectionBlock], max_chars: int | None = None
) -> list[list[SectionBlock]]:
    max_chars = max_chars or _BATCH_CALL_CHARS
    flat: list[SectionBlock] = []
    for block in blocks:
        flat.extend(_split_oversized_block(block, max_chars))
    chunks: list[list[SectionBlock]] = []
    current: list[SectionBlock] = []
    used = 0
    for block in flat:
        size = len(block.text) + 64
        if current and used + size > max_chars:
            chunks.append(current)
            current = []
            used = 0
        current.append(block)
        used += size
    if current:
        chunks.append(current)
    return chunks


def _page_chunks(
    pages: list[StoredPage], max_chars: int | None = None
) -> list[list[StoredPage]]:
    """按页分组，单组不超过 max_chars；不重叠，避免同一页被重复计数。"""
    max_chars = max_chars or _MAX_CALL_CHARS
    chunks: list[list[StoredPage]] = []
    current: list[StoredPage] = []
    used = 0
    for page in pages:
        size = len(page.text) + 32
        if current and used + size > max_chars:
            chunks.append(current)
            current = []
            used = 0
        current.append(page)
        used += size
    if current:
        chunks.append(current)
    return chunks or [[]]


def _split_context_chunks(context: str, max_chars: int | None = None) -> list[str]:
    """把带页码标记的上下文按页分组；没有页码标记时按字符硬切。"""
    max_chars = max_chars or _BATCH_CALL_CHARS
    matches = list(_CONTEXT_PAGE_RE.finditer(context))
    if not matches:
        return [context[start : start + max_chars] for start in range(0, len(context), max_chars)]
    blocks: list[str] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(context)
        blocks.append(context[match.start() : end].strip())

    chunks: list[str] = []
    current: list[str] = []
    used = 0
    for block in blocks:
        if current and used + len(block) > max_chars:
            chunks.append("\n\n".join(current))
            current = [current[-1]]
            used = len(current[0])
        current.append(block)
        used += len(block) + 2
    if current:
        chunks.append("\n\n".join(current))
    if len(chunks) > 1 and chunks[-1] == chunks[-2]:
        chunks.pop()
    return chunks or [context]


def _declaration_blocks(pages: list[StoredPage]) -> list[SectionBlock]:
    """按“本人声明/异议标注”关键词抓片段；这两类常是账户表格里的单元格，靠板块切分会漏。

    直接按页扫描，保证 page 是真实页码；报告末尾“报告说明/编制说明”里也有这两个词，
    但只是名词解释，遇到就停止。
    """
    snippets: list[SectionBlock] = []
    for page in pages:
        lines = [line.strip() for line in page.text.splitlines() if line.strip()]
        for index, line in enumerate(lines):
            if line.startswith(("报告说明", "编制说明")):
                lines = lines[:index]
                break
            if any(keyword in line for keyword in _DECLARATION_KEYWORDS):
                snippet = "\n".join(lines[index : index + 7])
                snippets.append(SectionBlock("声明与异议", page.page, snippet))
    return snippets


def _field_by_hint(item: dict, hints: tuple[str, ...]):
    """模型每次给同一条记录起的别名字段会变，按字段名关键词取第一个非空值。"""
    for field, value in item.items():
        if not isinstance(field, str) or value in (None, ""):
            continue
        if any(hint in field for hint in hints):
            return value
    return None


def _record_signature(item, key: str) -> str:
    if not isinstance(item, dict):
        return json.dumps(item, ensure_ascii=False, sort_keys=True)
    if key == "credit_details":
        parts = (
            item.get("account_id"),
            item.get("organization"),
            item.get("open_date"),
            item.get("business_type"),
        )
        if any(part not in (None, "") for part in parts):
            return "|".join(str(part or "") for part in parts)
    if key == "glossary":
        term = item.get("term")
        if term:
            return "term:" + str(term)
    if key == "guarantee_records":
        party_type = item.get("responsible_party_type") or _field_by_hint(
            item, ("party_type", "responsibility_type", "responsible")
        )
        amount = item.get("responsibility_amount") or _field_by_hint(item, ("amount",))
        # 分批边界会让同一条记录的 open_date 有时缺失，签名只取两批都稳定的核心字段
        parts = (
            party_type,
            item.get("organization"),
            item.get("business_type"),
            amount,
            item.get("balance"),
        )
        if any(part not in (None, "") for part in parts):
            return "guarantee:" + "|".join(str(part or "") for part in parts)
    if key == "recovery_records":
        # 分批时模型对同一条追偿记录会用不同别名字段，按核心值去重
        amount = item.get("claim_amount") or item.get("debt_amount") or _field_by_hint(
            item, ("amount",)
        )
        receive_date = _field_by_hint(item, ("receive", "receipt"))
        parts = (
            item.get("organization"),
            item.get("business_type"),
            item.get("original_creditor"),
            amount,
            receive_date,
        )
        if any(part not in (None, "") for part in parts):
            return "recovery:" + "|".join(str(part or "") for part in parts)
    # 其余明细按业务值去重：忽略 page 与空值，避免分批边界导致同一条记录重复
    payload = {
        field: value
        for field, value in item.items()
        if field not in ("page", "raw", "confidence", "value_status")
        and value not in (None, "", [], {})
    }
    return f"{key}:" + json.dumps(payload, ensure_ascii=False, sort_keys=True)


def _dedupe_records(items: list, key: str) -> list:
    seen: set[str] = set()
    result: list = []
    for item in items:
        signature = _record_signature(item, key)
        if signature in seen:
            continue
        seen.add(signature)
        result.append(item)
    return result


_CREDIT_ACCOUNT_KEYS = (
    "account_id",
    "credit_limit",
    "monthly_payment",
    "shared_credit_limit",
    "account_status",
    "repayment_method",
    "overdue_periods",
    "special_transactions",
    "repayment_status_raw",
)


def _is_credit_account(item) -> bool:
    if not isinstance(item, dict):
        return False
    # 只要出现信贷账户专有键就算信贷明细，即使值为 null（分批时模型常把空值也输出）
    return any(key in item for key in _CREDIT_ACCOUNT_KEYS)


def _is_guarantee_record(item) -> bool:
    if not isinstance(item, dict):
        return False
    return bool(item.get("responsible_party_type")) and not item.get("account_id")


def _normalize_guarantee_keys(report: dict) -> None:
    for item in report.get("guarantee_records") or []:
        if not isinstance(item, dict):
            continue
        if "responsible_party_type" not in item:
            for alias in ("responsible_person_type", "responsibility_type"):
                value = item.pop(alias, None)
                if value:
                    item["responsible_party_type"] = value
                    break


def _clean_report(report: dict) -> None:
    """修正模型跨类输出：信贷账户不得留在担保记录，担保记录不得留在信贷明细。"""
    _normalize_guarantee_keys(report)
    report["guarantee_records"] = [
        item
        for item in report.get("guarantee_records") or []
        if not _is_credit_account(item)
    ]
    report["credit_details"] = [
        item
        for item in report.get("credit_details") or []
        if not _is_guarantee_record(item)
    ]


def _merge_partials(partials: list[dict]) -> tuple[dict, dict]:
    """合并分批结果：头部字段取首个非空值，明细拼接后按业务键去重。"""
    report: dict = {key: ([] if key in _LIST_KEYS else {}) for key in SCHEMA_KEYS}
    evidence: dict[str, dict] = {}
    for data in partials:
        normalized = _normalize_report(data)
        _normalize_guarantee_keys(normalized)
        for key in SCHEMA_KEYS:
            if key in _LIST_KEYS:
                report[key].extend(normalized[key])
                continue
            for field_key, value in normalized[key].items():
                if field_key not in report[key] or report[key][field_key] in (None, "", [], {}):
                    report[key][field_key] = value
        raw_evidence = data.get("field_evidence")
        if isinstance(raw_evidence, dict):
            for field_key, item in raw_evidence.items():
                if not isinstance(item, dict):
                    continue
                current = evidence.get(field_key)
                if current is None or (
                    current.get("value") is None and item.get("value") is not None
                ):
                    evidence[field_key] = item
    for key in _LIST_KEYS:
        report[key] = _dedupe_records(report[key], key)
    _clean_report(report)
    report["report_meta"].setdefault("schema_version", "2.2")
    return report, evidence


def _reconcile_counts(evidence: dict, report: dict) -> None:
    """担保笔数按明细条数回填：本项目的 guarantee_records 同时包含担保责任与
    其他相关还款责任，头部批次只看到汇总时容易少算；skill §6 要求汇总=明细条数。
    信贷账户数、查询条数不做回填，避免掩盖明细漏抽。
    """
    items = report.get("guarantee_records") or []
    if not items:
        return
    first = items[0] if isinstance(items[0], dict) else {}
    item = evidence.get("guarantee_count")
    if isinstance(item, dict):
        item["value"] = len(items)
        if item.get("page") in (None, ""):
            item["page"] = first.get("page")
        return
    evidence["guarantee_count"] = {
        "value": len(items),
        "raw": len(items),
        "page": first.get("page"),
        "confidence": 0.9,
    }


def _request_json(
    client: LLMClient, system_prompt: str, user_prompt: str
) -> dict:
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
    return data


def _finalize(
    client: LLMClient, system_prompt: str, user_prompt: str, page_count: int
) -> tuple[dict, dict[str, dict], list[str]]:
    data = _request_json(client, system_prompt, user_prompt)
    evidence = data.get("field_evidence")
    if not isinstance(evidence, dict):
        evidence = {}
    report = _normalize_report(data)
    _clean_report(report)
    fields, warnings = validate_fields(evidence, page_count, report)
    return report, fields, warnings


def _finalize_batches(
    client: LLMClient,
    system_prompt: str,
    prompts: list[str],
    page_count: int,
) -> tuple[dict, dict[str, dict], list[str]]:
    partials = [_request_json(client, system_prompt, prompt) for prompt in prompts]
    report, evidence = _merge_partials(partials)
    _reconcile_counts(evidence, report)
    fields, warnings = validate_fields(evidence, page_count, report)
    return report, fields, warnings


def extract_report(
    client: LLMClient, pages: list[StoredPage]
) -> tuple[dict, dict[str, dict], list[str], list[SectionBlock]]:
    if not looks_like_credit_report(pages):
        raise ApiError("INVALID_INPUT", "无法识别为二代征信报告")

    blocks = split_sections(pages)
    total_chars = sum(len(block.text) for block in blocks)
    system_prompt = _system_prompt()
    stats = _PromptStats()
    if total_chars <= _MAX_CALL_CHARS or len(blocks) <= 1:
        report, fields, warnings = _finalize(
            client,
            system_prompt,
            _user_prompt(blocks, len(pages), stats=stats),
            len(pages),
        )
        return _finish(report, fields, warnings, blocks, pages, stats)

    groups = (
        (("report_meta", "personal_info", "credit_summary"), _HEADER_SECTIONS),
        (("credit_details",), _DETAIL_SECTIONS),
        (("guarantee_records", "recovery_records"), _DETAIL_SECTIONS),
        (("public_records", "query_records"), _OTHER_SECTIONS),
    )
    plans: list[tuple[tuple[str, ...], list[SectionBlock]]] = []
    for keys, sections in groups:
        group_blocks = [block for block in blocks if block.section in sections]
        for chunk in _chunk_section_blocks(group_blocks):
            plans.append((keys, chunk))
    declaration_blocks = _declaration_blocks(pages)
    if declaration_blocks:
        plans.append((("declarations",), declaration_blocks))
    # “说明/术语”页按板块送抽取；没有这个标题的老版式再退回最后两页兜底，
    # 否则夹在中间的说明页永远进不了抽取上下文，等于静默丢页。
    glossary_blocks = [
        block for block in blocks if block.section in _GLOSSARY_SECTIONS
    ]
    if glossary_blocks:
        for chunk in _chunk_section_blocks(glossary_blocks):
            plans.append((("glossary",), chunk))
    else:
        tail_blocks = [
            SectionBlock(section="原文", page=page.page, text=page.text)
            for page in pages[-2:]
        ]
        if tail_blocks:
            plans.append((("glossary",), tail_blocks))
    if not plans:
        report, fields, warnings = _finalize(
            client,
            system_prompt,
            _user_prompt(blocks, len(pages), stats=stats),
            len(pages),
        )
        return _finish(report, fields, warnings, blocks, pages, stats)

    prompts = [
        _user_prompt(chunk, len(pages), index, len(plans), keys=keys, stats=stats)
        for index, (keys, chunk) in enumerate(plans, start=1)
    ]
    report, fields, warnings = _finalize_batches(
        client, system_prompt, prompts, len(pages)
    )
    return _finish(report, fields, warnings, blocks, pages, stats)


def _finish(
    report: dict,
    fields: dict[str, dict],
    warnings: list[str],
    blocks: list[SectionBlock],
    pages: list[StoredPage],
    stats: _PromptStats,
) -> tuple[dict, dict[str, dict], list[str], list[SectionBlock]]:
    notices = _apply_coverage(report, {page.page for page in pages}, stats)
    return report, fields, notices + warnings, blocks


def _context_user_prompt(
    context: str, page_count: int, part: int = 1, total: int = 1
) -> str:
    prompt = (
        "以下是从本项目向量库检索出的报告片段（标注了页码）。\n"
        "要求：\n"
        "1. " + SCHEMA_RULE + "\n"
        "2. " + EVIDENCE_RULE + "\n"
        "3. 只依据这些片段抽取；片段没有覆盖的字段给 null，不要用常识或猜测补齐。\n"
        f"4. 本报告共 {page_count} 页；页码以片段标注的【第 N 页】为准，不要编造页码。\n"
        "5. " + DETAIL_RULE + "\n"
        "6. 术语/还款状态说明按“符号 + 释义”成对输出，definition 不超过 60 字，"
        "不要把单个符号拆成多条；同一符号只出现一次，不得出现重复键。\n"
        "7. 担保明细只输出到 `guarantee_records`；带账户标识、授信额度、月还款额的信贷账户"
        "不得写入担保记录，反之亦然。\n"
    )
    if total > 1:
        prompt += (
            f"8. 本报告分 {total} 批抽取，这是第 {part} 批：只依据本批片段输出；"
            "未出现的明细不要编造，未出现的顶层键给空对象或空数组。\n"
        )
    return prompt + "\n" + context


def extract_report_from_context(
    client: LLMClient, context: str, page_count: int
) -> tuple[dict, dict[str, dict], list[str]]:
    """从向量库检索出的片段抽取；片段未覆盖的字段必须为 null，不得猜测。"""
    if len(context.strip()) < 500:
        raise ApiError("NO_CONTENT", "向量库检索结果为空，无法抽取")
    system_prompt = _system_prompt()
    chunks = _split_context_chunks(context)
    if len(chunks) <= 1:
        return _finalize(
            client, system_prompt, _context_user_prompt(context, page_count), page_count
        )
    prompts = [
        _context_user_prompt(chunk, page_count, index, len(chunks))
        for index, chunk in enumerate(chunks, start=1)
    ]
    return _finalize_batches(client, system_prompt, prompts, page_count)


def extract_and_store(
    conn,
    job_id: str,
    pages: list[StoredPage],
    client: LLMClient,
    token_budget: int | None = None,
):
    report, fields, warnings, blocks = extract_report(client, pages)
    usage = getattr(client, "usage_totals", None) or getattr(client, "last_usage", None)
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
