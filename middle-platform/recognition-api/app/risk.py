"""规则化风险解读与 PDF 导出。

解读只使用报告字段的数值与状态，不调用模型，便于核对与测试；
固定附带免责声明，避免被当成信贷决策建议。
"""

import pymupdf

from .jobs import now_iso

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

_PAGE_WIDTH = 595
_PAGE_HEIGHT = 842
_MARGIN = 50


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
    """逐行写入 A4；超出页面自动换页。"""

    def __init__(self) -> None:
        self.doc = pymupdf.open()
        self.page = None
        self.y = 0

    def new_page(self) -> None:
        self.page = self.doc.new_page(width=_PAGE_WIDTH, height=_PAGE_HEIGHT)
        self.y = _MARGIN

    def line(self, text: str, *, size: int = 11, gap: int = 6) -> None:
        if self.page is None:
            self.new_page()
        if self.y + size + gap > _PAGE_HEIGHT - _MARGIN:
            self.new_page()
        self.page.insert_text(
            (_MARGIN, self.y), text, fontname="china-s", fontsize=size
        )
        self.y += size + gap

    def wrap(self, text: str, *, size: int = 11, width: int = 38) -> None:
        while len(text) > width:
            self.line(text[:width], size=size)
            text = text[width:]
        self.line(text, size=size)


def export_pdf(job_id: str, fields: dict[str, dict], risk: dict) -> bytes:
    """生成不嵌原文的结果 PDF：核心字段 + 页码 + 状态 + 风险解读 + 免责声明。"""
    writer = _Writer()
    writer.new_page()
    writer.line("征信报告识别结果", size=18, gap=12)
    writer.line(f"任务号：{job_id}", size=10, gap=4)
    writer.line(f"生成时间：{risk.get('generated_at', '')}", size=10, gap=10)

    writer.line("一、核心字段", size=14, gap=8)
    for key, label in CORE_FIELDS:
        item = fields.get(key) or {}
        value = item.get("value")
        value_text = "—" if value in (None, "") else str(value)
        status = STATUS_LABELS.get(
            str(item.get("status") or "missing"), str(item.get("status") or "")
        )
        page = item.get("page")
        suffix = f"（第 {page} 页，{status}）" if page else f"（{status}）"
        writer.wrap(f"{label}：{value_text}{suffix}")

    writer.y += 6
    writer.line("二、风险解读", size=14, gap=8)
    for point in risk.get("points", []):
        writer.wrap(f"· {point}")

    writer.y += 6
    writer.line("三、免责声明", size=14, gap=8)
    writer.wrap(str(risk.get("disclaimer") or DISCLAIMER), size=10, width=42)
    writer.wrap("本报告由系统自动生成，字段与页码以原始报告为准。", size=10, width=42)

    data = writer.doc.tobytes()
    writer.doc.close()
    return data
