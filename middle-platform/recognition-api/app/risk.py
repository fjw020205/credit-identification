"""规则化风险解读与 PDF 导出。

解读只使用报告字段的数值与状态，不调用模型，便于核对与测试；
固定附带免责声明，避免被当成信贷决策建议。
"""

import pymupdf

from .jobs import now_iso
from .logging_setup import mask_text

DISCLAIMER = "本解读由规则自动生成，仅供参考，不构成信贷建议。"

CORE_FIELDS: tuple[tuple[str, str], ...] = (
    ("name", "姓名"),
    ("id_type", "证件类型"),
    ("id_number", "证件号码"),
    ("report_id", "报告编号"),
    ("report_time", "报告时间"),
    ("credit_account_count", "信贷账户数"),
    ("overdue_account_count", "逾期账户数"),
    ("overdue_amount", "逾期金额"),
    ("query_record_count", "查询记录条数"),
    ("guarantee_count", "担保笔数"),
)

STATUS_LABELS = {"ok": "正常", "uncertain": "需复核", "missing": "未识别"}

# 明细板块顺序与页面一致；报告里没有的板块不输出
SECTION_DEFS: tuple[tuple[str, str], ...] = (
    ("report_meta", "报告信息"),
    ("personal_info", "个人信息"),
    ("credit_summary", "信贷汇总"),
    ("credit_details", "信贷明细"),
    ("recovery_records", "追偿记录"),
    ("guarantee_records", "担保记录"),
    ("public_records", "公共记录"),
    ("query_records", "查询记录"),
    ("declarations", "声明与异议"),
    ("glossary", "术语表"),
)

LABELS = {
    "organization": "机构",
    "business_type": "业务类型",
    "account_id": "账户标识",
    "currency": "币种",
    "credit_limit": "授信额度",
    "shared_credit_limit": "共享额度",
    "balance": "余额",
    "monthly_payment": "月还款额",
    "account_status": "账户状态",
    "open_date": "开户日期",
    "end_date": "到期日期",
    "repayment_method": "还款方式",
    "guarantee_type": "担保方式",
    "five_level_classification": "五级分类",
    "overdue_periods": "逾期期数",
    "overdue_amount": "逾期金额",
    "special_transactions": "特殊交易",
    "repayment_status_raw": "还款状态",
    "claim_receive_date": "债权接收日期",
    "original_creditor": "原债权人",
    "original_business_type": "原业务类型",
    "claim_amount": "债权金额",
    "repayment_status_at_transfer": "转让时还款状态",
    "last_repayment_date": "最近还款日期",
    "responsible_party_type": "责任类型",
    "responsibility_amount": "责任金额",
    "overdue_months": "逾期月数",
    "date": "日期",
    "institution": "机构",
    "reason": "原因",
    "type": "类型",
    "term": "术语",
    "definition": "释义",
    "content": "内容",
    "report_id": "报告编号",
    "query_time": "查询时间",
    "subject_name": "主体姓名",
    "id_type": "证件类型",
    "id_number": "证件号码",
    "query_org": "查询机构",
    "query_reason": "查询原因",
    "schema_version": "Schema 版本",
    "overall_confidence": "整体置信度",
    "name": "姓名",
    "gender": "性别",
    "birth_date": "出生日期",
    "marital_status": "婚姻状况",
    "education": "学历",
    "address": "地址",
    "phone": "手机号",
    "loan_count": "贷款账户数",
    "credit_card_count": "信用卡账户数",
    "overdue_count": "逾期账户数",
    "total_debt_amount": "负债总额",
}

ORDINALS = "一二三四五六七八九十"

_PAGE_WIDTH = 595
_PAGE_HEIGHT = 842
_MARGIN = 50
_FOOTER_NOTE = "本文件不含报告原文与 OCR 逐行文本；导出流水号可在审计中查证操作人与时间。"


def _number(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = (
        str(value)
        .strip()
        .replace(",", "")
        .replace("，", "")
        .replace("元", "")
        .replace("¥", "")
        .replace("￥", "")
    )
    try:
        return float(text)
    except ValueError:
        return None


def _count(value) -> int | None:
    number = _number(value)
    return int(number) if number is not None else None


def build_risk(fields: dict[str, dict]) -> dict:
    """由核心字段生成风险点；fields 结构同 GET /v1/reports/{job_id}。"""
    points: list[str] = []

    def value_of(key: str):
        return (fields.get(key) or {}).get("value")

    overdue_accounts = _count(value_of("overdue_account_count"))
    overdue_amount = _number(value_of("overdue_amount"))
    guarantees = _count(value_of("guarantee_count"))
    queries = _count(value_of("query_record_count"))
    accounts = _count(value_of("credit_account_count"))

    if overdue_accounts and overdue_accounts > 0:
        points.append(f"存在 {overdue_accounts} 个逾期账户，需重点核对还款记录。")
    if overdue_amount and overdue_amount > 0:
        points.append(f"逾期金额合计 {overdue_amount:,.2f} 元。")
    if guarantees and guarantees > 0:
        points.append(f"对外担保 {guarantees} 笔，存在或有负债。")
    if queries and queries >= 6:
        points.append(f"报告期内查询记录 {queries} 条，近期查询较多。")
    elif queries and queries > 0:
        points.append(f"报告期内查询记录 {queries} 条。")
    if accounts and accounts > 0:
        points.append(f"信贷账户 {accounts} 个。")

    review = [
        label
        for key, label in CORE_FIELDS
        if str((fields.get(key) or {}).get("status") or "missing")
        in ("uncertain", "missing")
    ]
    if review:
        points.append("以下字段需人工复核：" + "、".join(review) + "。")

    if not points:
        points.append("未发现明显逾期、担保或高频查询风险，仍需结合原始报告核对。")

    return {
        "points": points,
        "disclaimer": DISCLAIMER,
        "generated_at": now_iso(),
    }


class _Writer:
    """逐行写入 A4；超出页面自动换页，写完再补页脚页码。"""

    def __init__(self) -> None:
        self.doc = pymupdf.open()
        self.page = None
        self.y = 0

    def new_page(self) -> None:
        self.page = self.doc.new_page(width=_PAGE_WIDTH, height=_PAGE_HEIGHT)
        self.y = _MARGIN

    def ensure(self, height: int) -> None:
        if self.page is None or self.y + height > _PAGE_HEIGHT - _MARGIN:
            self.new_page()

    def line(self, text: str, *, size: int = 11, gap: int = 6) -> None:
        if self.page is None:
            self.new_page()
        if self.y + size + gap > _PAGE_HEIGHT - _MARGIN:
            self.new_page()
        # 出口统一打码：证件号、手机号、卡号不落进导出文件
        self.page.insert_text(
            (_MARGIN, self.y), mask_text(text), fontname="china-s", fontsize=size
        )
        self.y += size + gap

    def wrap(self, text: str, *, size: int = 11, width: int = 38) -> None:
        while len(text) > width:
            self.line(text[:width], size=size)
            text = text[width:]
        self.line(text, size=size)

    def footers(self, serial: str | None = None, exported_at: str = "") -> None:
        total = self.doc.page_count
        stamp = exported_at[:16].replace("T", " ")
        for index, page in enumerate(self.doc, start=1):
            tail = f" · 导出流水 {serial}" if serial else ""
            if stamp:
                tail += f" · 导出时间 {stamp}"
            page.insert_text(
                (_MARGIN, _PAGE_HEIGHT - 30),
                f"第 {index} / {total} 页{tail}",
                fontname="china-s",
                fontsize=8,
            )


def _value_text(value) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (list, tuple)):
        return "、".join(_value_text(item) for item in value) if value else "—"
    if isinstance(value, dict):
        return "；".join(f"{k}={_value_text(v)}" for k, v in value.items()) or "—"
    return str(value)


def _rows_of(item: dict) -> tuple[object, list[tuple[str, str]]]:
    """把一条明细拆成（页码, 键值行）；其余字段按原顺序保留中文标签。"""
    page = item.get("page")
    rows = [
        (LABELS.get(key, key), _value_text(value))
        for key, value in item.items()
        if key != "page" and value not in (None, "", [], {})
    ]
    return page, rows


def _has_detail(data) -> bool:
    if data is None:
        return False
    if isinstance(data, (list, tuple)):
        return any(_has_detail(item) for item in data)
    if isinstance(data, dict):
        return bool(data)
    return data != ""


def _write_detail(writer: _Writer, data) -> None:
    """写一个板块的明细：对象逐行、列表逐条带页码。"""
    if isinstance(data, dict):
        page, rows = _rows_of(data)
        for label, text in rows:
            writer.wrap(f"  {label}：{text}", size=10, width=40)
        if page:
            writer.wrap(f"  页码：第 {page} 页", size=10, width=40)
        return

    if isinstance(data, (list, tuple)):
        for index, item in enumerate(data, start=1):
            if isinstance(item, dict):
                page, rows = _rows_of(item)
                if not rows and not page:
                    continue
                suffix = f"（第 {page} 页）" if page else ""
                writer.ensure(40)
                writer.line(f"  第 {index} 条{suffix}", size=10, gap=4)
                for label, text in rows:
                    writer.wrap(f"    {label}：{text}", size=10, width=38)
            else:
                writer.wrap(f"  · {_value_text(item)}", size=10, width=40)
        return

    writer.wrap(f"  {_value_text(data)}", size=10, width=40)


def export_pdf(
    job_id: str,
    fields: dict[str, dict],
    risk: dict,
    report: dict | None = None,
    warnings: list[str] | None = None,
    serial: str | None = None,
) -> bytes:
    """生成不嵌原文的结果 PDF：核心字段、复核项、解读、明细板块、页码、免责声明。"""
    writer = _Writer()
    writer.new_page()
    writer.line("征信报告识别结果", size=18, gap=12)
    writer.line(f"任务号：{job_id}", size=10, gap=4)
    writer.line(f"生成时间：{risk.get('generated_at', '')}", size=10, gap=10)

    ordinal_index = 0

    def section_title(title: str) -> None:
        nonlocal ordinal_index
        ordinal_index += 1
        writer.ensure(48)
        writer.y += 6
        writer.line(f"{ORDINALS[ordinal_index - 1]}、{title}", size=14, gap=8)

    section_title("核心字段")
    for key, label in CORE_FIELDS:
        item = fields.get(key) or {}
        status = STATUS_LABELS.get(
            str(item.get("status") or "missing"), str(item.get("status") or "")
        )
        page = item.get("page")
        suffix = f"（第 {page} 页，{status}）" if page else f"（{status}）"
        writer.wrap(f"{label}：{_value_text(item.get('value'))}{suffix}")

    review = [
        (label, fields.get(key) or {})
        for key, label in CORE_FIELDS
        if str((fields.get(key) or {}).get("status") or "missing")
        in ("uncertain", "missing")
    ]
    if review:
        section_title("需人工复核")
        for label, item in review:
            status = STATUS_LABELS.get(
                str(item.get("status") or "missing"), str(item.get("status") or "")
            )
            writer.wrap(f"{label}：{_value_text(item.get('value'))}（{status}）")

    section_title("风险解读")
    for point in risk.get("points", []):
        writer.wrap(f"· {point}")

    if warnings:
        section_title("识别提示")
        for warn in warnings:
            writer.wrap(f"· {warn}")

    summary = report or {}
    present = [
        (key, title) for key, title in SECTION_DEFS if _has_detail(summary.get(key))
    ]
    if present:
        section_title("报告明细")
        for number, (key, title) in enumerate(present, start=1):
            writer.ensure(40)
            writer.line(f"{number}. {title}", size=12, gap=6)
            _write_detail(writer, summary.get(key))

    section_title("免责声明")
    writer.wrap(str(risk.get("disclaimer") or DISCLAIMER), size=10, width=42)
    writer.wrap("本报告由系统自动生成，字段与页码以原始报告为准。", size=10, width=42)
    writer.wrap(_FOOTER_NOTE, size=10, width=42)

    writer.footers(serial, str(risk.get("generated_at") or ""))
    data = writer.doc.tobytes()
    writer.doc.close()
    return data

