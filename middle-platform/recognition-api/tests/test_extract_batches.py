"""分批抽取：分组、合并去重、上下文分批与 usage 累加。"""

import httpx

import app.extract as extract_mod
from app.extract import (
    _chunk_section_blocks,
    _clean_report,
    _declaration_blocks,
    _merge_partials,
    _page_chunks,
    _reconcile_counts,
    _split_context_chunks,
    extract_report,
    extract_report_from_context,
)
from app.sections import SectionBlock, _match_heading
from app.sections import split_sections
from app.llm import DeepSeekClient
from app.pages import StoredPage

from test_extract import valid_response

EVIDENCE = valid_response()["field_evidence"]


class BatchLLM:
    def __init__(self):
        self.calls: list[str] = []
        self.last_usage = {
            "model": "deepseek-flash",
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "latency_ms": 1000,
        }
        self.usage_totals = {
            "model": "deepseek-flash",
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "latency_ms": 0,
        }

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict:
        self.calls.append(user_prompt)
        part = 1
        for number in (1, 2, 3, 4, 5):
            if f"这是第 {number} 批" in user_prompt:
                part = number
        account = {
            "account_id": f"A{part}",
            "organization": "某银行",
            "business_type": "贷款",
            "page": part,
        }
        details = [account]
        if part > 1:
            details.append(
                {
                    "account_id": f"A{part - 1}",
                    "organization": "某银行",
                    "business_type": "贷款",
                    "page": part - 1,
                }
            )
        return {
            "report_meta": {"schema_version": "2.2"},
            "personal_info": {"name": "张三"} if part == 1 else {},
            "credit_summary": {},
            "credit_details": details,
            "recovery_records": [],
            "guarantee_records": [],
            "public_records": [],
            "query_records": [],
            "declarations": [],
            "glossary": [],
            "field_evidence": EVIDENCE if part == 1 else {},
        }


def _pages(count: int = 3) -> list[StoredPage]:
    headings = ["报告头", "信贷交易信息明细", "查询记录"]
    return [
        StoredPage(
            page=index + 1,
            text=f"征信报告\n{headings[index]}\n" + "数据" * 2000,
            source="text",
            bbox=None,
        )
        for index in range(count)
    ]


def test_page_chunks_limits_without_overlap():
    pages = _pages()
    chunks = _page_chunks(pages, max_chars=5000)
    assert [[page.page for page in chunk] for chunk in chunks] == [[1], [2], [3]]


def test_split_context_chunks_by_page_markers():
    context = "【第 1 页】\n" + "甲" * 2500 + "\n【第 2 页】\n" + "乙" * 2500
    chunks = _split_context_chunks(context, max_chars=3000)
    assert len(chunks) == 2
    assert "甲" in chunks[0]
    assert "【第 2 页】" in chunks[1]


def test_merge_partials_prefers_first_header_and_dedupes_details():
    first = {
        "report_meta": {"report_id": "R1"},
        "personal_info": {"name": "张三"},
        "credit_details": [{"account_id": "A1", "organization": "某银行"}],
    }
    second = {
        "report_meta": {"report_id": ""},
        "personal_info": {"name": ""},
        "credit_details": [
            {"account_id": "A1", "organization": "某银行"},
            {"account_id": "A2", "organization": "某银行"},
        ],
        "field_evidence": {"name": {"value": "张三", "page": 1}},
    }
    report, evidence = _merge_partials([first, second])
    assert report["report_meta"]["report_id"] == "R1"
    assert report["personal_info"]["name"] == "张三"
    assert len(report["credit_details"]) == 2
    assert evidence["name"]["value"] == "张三"


def test_clean_report_removes_cross_category_records():
    report = {
        "guarantee_records": [
            {"account_id": "A1", "credit_limit": 1000},
            {"account_id": None, "account_status": "正常", "credit_limit": None},
            {"organization": "某银行", "responsible_person_type": "保证"},
        ],
        "credit_details": [
            {"responsible_party_type": "保证"},
            {"account_id": "A2"},
        ],
    }
    _clean_report(report)
    assert len(report["guarantee_records"]) == 1
    assert report["guarantee_records"][0]["responsible_party_type"] == "保证"
    assert report["credit_details"] == [{"account_id": "A2"}]


def test_benren_shengming_is_not_a_section_heading():
    pages = [
        StoredPage(
            page=1,
            text="二信息概要\n信贷账户数：15\n三信贷交易信息明细\n账户A\n本人声明\n账户B",
            source="text",
            bbox=None,
        ),
        StoredPage(page=2, text="查询记录\n查询机构A", source="text", bbox=None),
    ]
    blocks = split_sections(pages)
    assert all(block.section != "声明与异议" for block in blocks)
    assert any(
        "账户B" in block.text and block.section == "信贷交易信息明细" for block in blocks
    )


def test_merge_partials_dedupes_records_with_alias_keys():
    """分批时模型对同一担保/追偿记录会用不同字段名，去重后不能翻倍。"""
    first = {
        "guarantee_records": [
            {
                "organization": "某银行",
                "business_type": "个人经营性贷款",
                "open_date": "2020-05-15",
                "responsibility_amount": 200000.0,
                "responsible_party_type": "保证",
                "contract_id": "C1",
                "page": 10,
            }
        ],
        "recovery_records": [
            {
                "organization": "某资产管理公司",
                "business_type": "资产处置",
                "original_creditor": "某银行",
                "claim_amount": 50000.0,
                "receive_date": "2024-11-09",
                "page": 4,
            }
        ],
    }
    second = {
        "guarantee_records": [
            {
                "organization": "某银行",
                "business_type": "个人经营性贷款",
                "responsibility_amount": 200000.0,
                "responsible_party_type": "保证",
                "guarantee_contract_id": "C1",
                "page": 10,
            }
        ],
        "recovery_records": [
            {
                "organization": "某资产管理公司",
                "business_type": "资产处置",
                "original_creditor": "某银行",
                "claim_amount": 50000.0,
                "claim_receipt_date": "2024-11-09",
                "page": 4,
            }
        ],
    }
    report, _evidence = _merge_partials([first, second])
    assert len(report["guarantee_records"]) == 1
    assert len(report["recovery_records"]) == 1


def test_declaration_blocks_use_real_page_and_skip_notes():
    pages = [
        StoredPage(
            page=1,
            text="异议标注\n添加日期\n职业信息正处在异议处理期。\n2025.05.12",
            source="text",
            bbox=None,
        ),
        StoredPage(
            page=2,
            text="本人声明\n添加日期\n逾期因出差造成。\n2021.03.01",
            source="text",
            bbox=None,
        ),
        StoredPage(
            page=3,
            text="报告说明\n16. 本人声明是信息主体对信用报告中的信息所附注的简要说明。",
            source="text",
            bbox=None,
        ),
    ]
    snippets = _declaration_blocks(pages)
    assert [block.page for block in snippets] == [1, 2]
    assert all(block.section == "声明与异议" for block in snippets)
    assert any("职业信息正处在异议处理期" in block.text for block in snippets)


def test_reconcile_counts_uses_detail_lengths():
    evidence = {"guarantee_count": {"value": 2, "page": None, "confidence": 0.8}}
    report = {
        "credit_details": [{"page": 4}, {"page": 5}],
        "query_records": [{"page": 13}],
        "guarantee_records": [{"page": 10}, {"page": 11}, {"page": 10}, {"page": 11}],
    }
    _reconcile_counts(evidence, report)
    assert evidence["guarantee_count"]["value"] == 4
    assert evidence["guarantee_count"]["page"] == 10
    # 信贷账户数、查询条数不回填，避免掩盖明细漏抽
    assert "credit_account_count" not in evidence
    assert "query_record_count" not in evidence


def test_chunk_section_blocks_splits_oversized_single_page():
    """单页文本超长（如 50+ 账户挤在一页）也要按行再切，不能整块送模型。"""
    block = SectionBlock(
        "信贷交易信息明细", 4, "账户 某银行 贷款 余额 1000.00 正常\n" * 400
    )
    chunks = _chunk_section_blocks([block], max_chars=3000)
    assert len(chunks) >= 2
    assert all(sum(len(item.text) for item in chunk) <= 3000 for chunk in chunks)
    assert all(item.page == 4 for chunk in chunks for item in chunk)


def test_match_heading_real_layout():
    """真实报告标题：机构查询记录明细、说 明。"""
    assert _match_heading("机构查询记录明细") == "查询记录"
    assert _match_heading("说 明") == "术语与说明"


def test_table_declaration_is_not_treated_as_heading():
    """表格单元格里的“本人声明/异议标注”不是板块标题，不能把后面几页误标成声明板块。"""
    pages = [
        StoredPage(page=1, text="三信贷交易信息明细\n账户A\n本人声明", source="text", bbox=None),
        StoredPage(page=2, text="账户B\n异议标注", source="text", bbox=None),
        StoredPage(page=3, text="账户C", source="text", bbox=None),
    ]
    blocks = split_sections(pages)
    assert [block.section for block in blocks] == ["信贷交易信息明细"] * 3
    assert [block.page for block in blocks] == [1, 2, 3]


def test_split_sections_flushes_per_page():
    """板块跨页时每页单独成块，页码才不会错位，超大板块也能按页切小。"""
    pages = [
        StoredPage(page=1, text="三信贷交易信息明细\n账户A", source="text", bbox=None),
        StoredPage(page=2, text="账户B", source="text", bbox=None),
        StoredPage(page=3, text="账户C", source="text", bbox=None),
    ]
    blocks = split_sections(pages)
    assert [(block.section, block.page) for block in blocks] == [
        ("信贷交易信息明细", 1),
        ("信贷交易信息明细", 2),
        ("信贷交易信息明细", 3),
    ]


def test_extract_report_batches_large_report(monkeypatch):
    monkeypatch.setattr(extract_mod, "_MAX_CALL_CHARS", 5000)
    monkeypatch.setattr(extract_mod, "_BATCH_CALL_CHARS", 3000)
    llm = BatchLLM()
    report, fields, warnings, blocks = extract_report(llm, _pages())
    assert len(llm.calls) >= 3
    ids = {item["account_id"] for item in report["credit_details"]}
    assert {"A1", "A2", "A3"}.issubset(ids)
    assert report["personal_info"]["name"] == "张三"
    assert set(fields) == set(EVIDENCE)
    assert blocks


def test_extract_from_context_batches(monkeypatch):
    monkeypatch.setattr(extract_mod, "_BATCH_CALL_CHARS", 3000)
    context = "\n\n".join(
        f"【第 {page} 页】\n" + "征信数据" * 800 for page in (1, 2, 3)
    )
    llm = BatchLLM()
    report, fields, warnings = extract_report_from_context(llm, context, 3)
    assert len(llm.calls) >= 2
    assert report["credit_details"]
    assert set(fields) == set(EVIDENCE)


def test_user_prompt_records_truncated_pages(monkeypatch):
    header_len = len(extract_mod._user_prompt([], 3))
    monkeypatch.setattr(extract_mod, "_MAX_PROMPT_CHARS", header_len + 1000)
    blocks = [
        SectionBlock("信贷交易信息明细", page, "数据" * 400) for page in (1, 2, 3)
    ]
    stats = extract_mod._PromptStats()
    prompt = extract_mod._user_prompt(blocks, 3, stats=stats)
    # 第 2 页被部分截断、第 3 页整页没进提示词
    assert stats.covered == {1, 2}
    assert stats.truncated == {2}
    assert prompt.endswith("（文本过长已截断）")


def test_extract_report_reports_truncation_and_skipped_pages(monkeypatch):
    header_len = len(extract_mod._user_prompt([], 3))
    monkeypatch.setattr(extract_mod, "_MAX_PROMPT_CHARS", header_len + 100)
    llm = BatchLLM()
    report, _fields, warnings, _blocks = extract_report(llm, _pages())

    truncated = report["report_meta"]["pages_truncated"]
    missing = report["report_meta"]["missing_pages"]
    assert truncated
    assert missing
    assert any("页文本超长被截断" in warn for warn in warnings)
    assert any("未进入抽取上下文" in warn for warn in warnings)


def test_normal_report_has_no_truncation_warning():
    llm = BatchLLM()
    report, _fields, warnings, _blocks = extract_report(llm, _pages())
    assert report["report_meta"]["pages_truncated"] == []
    assert report["report_meta"]["missing_pages"] == []
    assert not any("被截断" in warn for warn in warnings)


def test_glossary_page_in_the_middle_is_still_extracted(monkeypatch):
    """说明/术语页夹在中间时不能丢：以前只取最后两页兜底，中间页等于没送抽取。"""
    pages = [
        StoredPage(page=1, text="报告头\n征信报告\n" + "数据" * 2000, source="text", bbox=None),
        StoredPage(page=2, text="三说明\n还款状态 N 表示正常", source="text", bbox=None),
        StoredPage(page=3, text="信贷交易信息明细\n" + "数据" * 2000, source="text", bbox=None),
        StoredPage(page=4, text="查询记录\n" + "数据" * 2000, source="text", bbox=None),
    ]
    monkeypatch.setattr(extract_mod, "_BATCH_CALL_CHARS", 3000)
    llm = BatchLLM()
    report, _fields, _warnings, _blocks = extract_report(llm, pages)

    assert any("【第 2 页 / 术语与说明】" in call for call in llm.calls)
    assert report["report_meta"]["missing_pages"] == []


def test_usage_totals_accumulate():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            },
        )

    client = DeepSeekClient(
        "key",
        "https://example.com",
        "deepseek-flash",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert client.complete_json("s", "u") == {"ok": True}
    assert client.complete_json("s", "u") == {"ok": True}
    assert client.usage_totals["prompt_tokens"] == 20
    assert client.usage_totals["completion_tokens"] == 4
    assert client.last_usage["prompt_tokens"] == 10
