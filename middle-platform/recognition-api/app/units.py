"""把结构化报告转成可检索的语义单元，写入 chunks 并向量化。

原文块负责“原文可追溯”，结构化单元负责“按事实检索”：一个账户/一条查询
就是一条可被向量召回的句子，避免模型只能从整页原文里自己找。
"""

from dataclasses import dataclass

from .chunks import insert_chunks
from .config import Settings
from .embeddings import Embedder, EmbeddingUnavailable
from .indexing import rebuild_job_index
from .sections import SectionBlock

MAX_UNITS = 300


@dataclass(frozen=True)
class ReportUnit:
    kind: str
    page: int
    text: str


def _money(value) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, (int, float)):
        return f"{value:,.2f}"
    return str(value)


def _line(*parts) -> str:
    return "，".join(str(part) for part in parts if part not in (None, "", "—"))


def _page(item: dict) -> int:
    page = item.get("page")
    return page if isinstance(page, int) and page > 0 else 1


def build_units(report: dict) -> list[ReportUnit]:
    units: list[ReportUnit] = []
    summary = report.get("credit_summary") or {}
    if summary:
        units.append(
            ReportUnit(
                "概要",
                1,
                _line(
                    "征信概要",
                    f"贷款账户 {summary.get('loan_count')} 个",
                    f"贷记卡账户 {summary.get('credit_card_count')} 个",
                    f"逾期账户 {summary.get('overdue_count')} 个",
                    f"逾期金额 {_money(summary.get('overdue_amount'))} 元",
                ),
            )
        )

    for item in report.get("credit_details") or []:
        units.append(
            ReportUnit(
                "信贷账户",
                _page(item),
                _line(
                    f"信贷账户 {item.get('organization') or '未知机构'}",
                    item.get("business_type"),
                    f"账号 {item.get('account_id')}",
                    f"授信额度 {_money(item.get('credit_limit'))} 元",
                    f"余额 {_money(item.get('balance'))} 元",
                    f"状态 {item.get('account_status')}",
                    f"逾期 {item.get('overdue_periods')} 期",
                    f"逾期金额 {_money(item.get('overdue_amount'))} 元",
                    f"五级分类 {item.get('five_level_classification')}",
                ),
            )
        )

    for item in report.get("recovery_records") or []:
        units.append(
            ReportUnit(
                "被追偿",
                _page(item),
                _line(
                    f"被追偿信息 {item.get('organization') or '未知机构'}",
                    item.get("business_type"),
                    f"债权金额 {_money(item.get('debt_amount'))} 元",
                    f"余额 {_money(item.get('balance'))} 元",
                    f"状态 {item.get('status')}",
                ),
            )
        )

    for item in report.get("guarantee_records") or []:
        units.append(
            ReportUnit(
                "担保责任",
                _page(item),
                _line(
                    f"担保责任 {item.get('organization') or '未知机构'}",
                    item.get("business_type"),
                    f"还款责任金额 {_money(item.get('liability_amount'))} 元",
                    f"余额 {_money(item.get('balance'))} 元",
                    f"状态 {item.get('status')}",
                ),
            )
        )

    for item in report.get("public_records") or []:
        units.append(
            ReportUnit(
                "公共信息",
                _page(item),
                _line(
                    f"公共信息 {item.get('type') or '记录'}",
                    item.get("content"),
                    item.get("organization"),
                ),
            )
        )

    for item in report.get("query_records") or []:
        units.append(
            ReportUnit(
                "查询记录",
                _page(item),
                _line(
                    f"查询记录 {item.get('date') or '未知日期'}",
                    item.get("institution"),
                    item.get("reason"),
                    item.get("type"),
                ),
            )
        )

    for item in report.get("declarations") or []:
        units.append(
            ReportUnit(
                "声明与异议",
                _page(item),
                _line(f"声明/异议 {item.get('type') or ''}", item.get("content")),
            )
        )

    for item in report.get("glossary") or []:
        units.append(
            ReportUnit(
                "术语",
                _page(item),
                _line(f"术语 {item.get('term') or ''}", item.get("definition")),
            )
        )

    return units[:MAX_UNITS]


def index_report_units(
    conn, job_id: str, report: dict, cfg: Settings, embedder: Embedder | None
) -> bool:
    """写入结构化单元并重建该任务索引；失败不影响任务成功。"""
    units = build_units(report)
    if not units:
        return False
    conn.execute(
        "DELETE FROM chunks WHERE job_id = ? AND section LIKE '结构化:%'", (job_id,)
    )
    pairs = insert_chunks(
        conn,
        job_id,
        [
            SectionBlock(section=f"结构化:{unit.kind}", page=unit.page, text=unit.text)
            for unit in units
        ],
    )
    conn.commit()
    if not pairs or embedder is None:
        return False
    try:
        return rebuild_job_index(conn, job_id, cfg, embedder)
    except EmbeddingUnavailable:
        return False
