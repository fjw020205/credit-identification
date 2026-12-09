"""Deep Agent 中台后端：LangGraph + DeepSeek Flash + 征信识别工具。"""

import json
import os
from pathlib import Path

import httpx
from deepagents import create_deep_agent
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

from pii import mask_pii

BASE_URL = os.getenv("RECOGNITION_API_BASE", "http://127.0.0.1:8021").rstrip("/")
USER_ID = os.getenv("RECOGNITION_USER_ID", "deepagent")
API_KEY = os.getenv("RECOGNITION_API_KEY", "")
TIMEOUT_SECONDS = 60.0

PROMPTS_DIR = Path(__file__).parent / "prompts"


def _read_prompt(name: str) -> str:
    try:
        return (PROMPTS_DIR / name).read_text(encoding="utf-8")
    except OSError:
        return ""


def _headers() -> dict[str, str]:
    headers = {"X-User-Id": USER_ID}
    if API_KEY:
        headers["X-Api-Key"] = API_KEY
    return headers


def _request(method: str, path: str, **kwargs):
    try:
        response = httpx.request(
            method,
            f"{BASE_URL}{path}",
            headers=_headers(),
            timeout=TIMEOUT_SECONDS,
            **kwargs,
        )
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        return {
            "error": f"HTTP {exc.response.status_code}",
            "detail": exc.response.text[:300],
        }
    except httpx.HTTPError as exc:
        return {"error": "中台不可用", "detail": str(exc)}


def _dump(data) -> str:
    # 工具输出统一打码，避免完整证件号/手机号/卡号进入模型与聊天记录
    return json.dumps(mask_pii(data), ensure_ascii=False)


@tool
def get_job_status(job_id: str) -> str:
    """查询识别任务状态：queued / processing / succeeded / failed。"""
    return _dump(_request("GET", f"/v1/jobs/{job_id}"))


@tool
def get_report_fields(job_id: str) -> str:
    """获取 10 个核心字段（含页码、状态、置信度）、板块页码与校验警告。"""
    data = _request("GET", f"/v1/reports/{job_id}")
    if "error" in data:
        return _dump(data)
    report_meta = (data.get("report") or {}).get("report_meta") or {}
    return _dump(
        {
            "job_id": job_id,
            "report_meta": report_meta,
            "fields": data.get("fields", {}),
            "sections": data.get("sections", []),
            "warnings": data.get("warnings", []),
            "usage": data.get("usage", {}),
        }
    )


@tool
def get_report_details(job_id: str) -> str:
    """获取完整结构化明细：账户、被追偿、担保、公共信息、查询、声明与术语。"""
    data = _request("GET", f"/v1/reports/{job_id}")
    if "error" in data:
        return _dump(data)
    report = data.get("report") or {}
    return _dump(
        {
            "job_id": job_id,
            "schema_version": data.get("schema_version"),
            "report_meta": report.get("report_meta") or {},
            "personal_info": report.get("personal_info") or {},
            "credit_summary": report.get("credit_summary") or {},
            "credit_details": report.get("credit_details") or [],
            "recovery_records": report.get("recovery_records") or [],
            "guarantee_records": report.get("guarantee_records") or [],
            "public_records": report.get("public_records") or [],
            "query_records": report.get("query_records") or [],
            "declarations": report.get("declarations") or [],
            "glossary": report.get("glossary") or [],
            "warnings": data.get("warnings", []),
        }
    )


@tool
def list_uncertain_fields(job_id: str) -> str:
    """列出状态不是 ok 的字段（uncertain / missing）及冲突值，供人工复核。"""
    data = _request("GET", f"/v1/reports/{job_id}")
    if "error" in data:
        return _dump(data)
    fields = data.get("fields", {})
    uncertain = {
        key: {
            "status": item.get("status"),
            "value": item.get("value"),
            "alternatives": item.get("alternatives", []),
            "page": item.get("page"),
            "raw": item.get("raw"),
        }
        for key, item in fields.items()
        if item.get("status") != "ok"
    }
    return _dump({"job_id": job_id, "uncertain_fields": uncertain})


@tool
def search_report(job_id: str, query: str, top_k: int = 5) -> str:
    """在当前报告内做关键词/语义检索，返回命中的子块、所在整页 parent_text、页码与分数。

    top_k 只接受 1–20，超出会被夹到边界；query 为空时用“报告摘要”。
    """
    query = (query or "").strip()[:200] or "报告摘要"
    top_k = max(1, min(int(top_k), 20))
    return _dump(
        _request(
            "POST",
            "/v1/search",
            json={"job_id": job_id, "query": query, "top_k": top_k},
        )
    )


@tool
def search_validated_samples(query: str, top_k: int = 3) -> str:
    """检索已脱敏、校验通过的历史样本，只作参考，不得覆盖当前报告结果。

    top_k 只接受 1–10，超出会被夹到边界。
    """
    query = (query or "").strip()[:200] or "报告摘要"
    top_k = max(1, min(int(top_k), 10))
    return _dump(
        _request(
            "POST",
            "/v1/search/samples",
            json={"query": query, "top_k": top_k},
        )
    )


TOOL_GUIDANCE = """
## 工具使用规则
- 用户给出任务 ID（j_ 开头）后，先查任务状态；未成功时不要编造结果。
- 抽取结果必须带页码；值不确定时列出 `alternatives`，并明确“需人工复核”。
- 样本检索结果只作参考，禁止覆盖当前报告字段。
- search_report 的 text 是命中子块，parent_text 是同一页全文；需要上下文时读 parent_text。
- 用户要“完整明细 / 全部账户 / 所有查询”时用 get_report_details；用 Markdown 表格展示，所有行都要列出，不得省略或用“等”代替。
- 表格列多时按业务分组：核心字段 → 信贷账户 → 查询记录 → 担保/被追偿 → 公共信息 → 术语；金额保留千分位，`null` 显示为“—”。
- 条数以工具返回为准，不要自己数或改写；回答前核对各数组长度。
- 回答简洁，先给结论，再列页码或不确定项。
- 聊天中证件号、手机号、卡号均已打码；不要尝试还原完整值，需要完整值请引导用户到结果页查看。
"""

SYSTEM_PROMPT = "\n\n".join(
    part
    for part in (
        _read_prompt("credit_report_extract_system_prompt.md"),
        _read_prompt("skill_credit_report_extract.md"),
        TOOL_GUIDANCE,
    )
    if part
)

model = ChatOpenAI(
    model=os.getenv("DEEPSEEK_MODEL", "deepseek-flash"),
    base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
    api_key=os.getenv("DEEPSEEK_API_KEY", "sk-placeholder"),
    temperature=0,
    extra_body={"thinking": {"type": "disabled"}},
)

agent = create_deep_agent(
    model=model,
    tools=[
        get_job_status,
        get_report_fields,
        get_report_details,
        list_uncertain_fields,
        search_report,
        search_validated_samples,
    ],
    system_prompt=SYSTEM_PROMPT,
)
