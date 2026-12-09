"""Deep Agent 中台后端：LangGraph + DeepSeek Flash + 征信识别工具。"""

import json
import os
from pathlib import Path

import httpx
from deepagents import (
    GeneralPurposeSubagentProfile,
    HarnessProfile,
    create_deep_agent,
    register_harness_profile,
)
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


# 问答 Agent 只做“查结果 + 组织回答”，不再加载抽取用的长提示词；
# 抽取提示词仍留在同一目录，供 recognition-api 使用。
SYSTEM_PROMPT = _read_prompt("agent_chat_system_prompt.md")

# Deep Agents 默认附带文件系统与子 Agent 工具，问答场景用不到，且单轮约多耗 2300 tokens。
# 只保留业务工具，去掉内置工具和默认通用子 Agent。
_BUILTIN_TOOL_NAMES = frozenset(
    {"ls", "read_file", "write_file", "edit_file", "glob", "grep", "execute", "task"}
)

MODEL_NAME = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
register_harness_profile(
    f"openai:{MODEL_NAME}",
    HarnessProfile(
        excluded_tools=_BUILTIN_TOOL_NAMES,
        general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),
    ),
)

model = ChatOpenAI(
    model=MODEL_NAME,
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
