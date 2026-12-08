"""核心字段校验、规范化与勾稽。

模型只负责“读出来”，这里负责“能不能标 ok”：
格式、枚举、身份证校验位、金额/日期规范化、汇总与明细勾稽、冲突合并。
"""

import re
from datetime import date
from typing import Any

CORE_FIELDS: tuple[str, ...] = (
    "name",
    "id_type",
    "id_number",
    "report_id",
    "report_time",
    "credit_account_count",
    "overdue_account_count",
    "overdue_amount",
    "query_record_count",
    "guarantee_count",
)

FIELD_LABELS = {
    "name": "姓名",
    "id_type": "证件类型",
    "id_number": "证件号码",
    "report_id": "报告编号",
    "report_time": "报告时间",
    "credit_account_count": "信贷账户数",
    "overdue_account_count": "逾期账户数",
    "overdue_amount": "逾期金额",
    "query_record_count": "查询记录条数",
    "guarantee_count": "担保笔数",
}

ID_TYPES = {"身份证", "护照", "军官证", "其他"}
ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
ID_CHECK_CODES = "10X98765432"
DATE_RE = re.compile(r"(\d{4})\D{1,3}(\d{1,2})\D{1,3}(\d{1,2})")
NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")
COUNT_RE = re.compile(r"\d+")


def id_checksum_ok(value: str) -> bool:
    """GB 11643 身份证校验位。"""
    if len(value) != 18 or not value[:17].isdigit() or not value[17].isalnum():
        return False
    total = sum(int(char) * weight for char, weight in zip(value[:17], ID_WEIGHTS))
    return ID_CHECK_CODES[total % 11] == value[17].upper()


def clean_id_number(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().replace(" ", "")
    # 全角数字转半角
    text = text.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    return text.upper() or None


def normalize_date(value: Any) -> str | None:
    """把 2025.01.01 / 2025年1月1日 / 2025/01/01 统一成 YYYY-MM-DD。"""
    if value is None:
        return None
    match = DATE_RE.search(str(value))
    if match is None:
        return None
    year, month, day = (int(part) for part in match.groups())
    try:
        parsed = date(year, month, day)
    except ValueError:
        return None
    if parsed > date.today():
        return None
    return parsed.isoformat()


def normalize_amount(value: Any, raw: Any = None) -> float | None:
    source = value if value not in (None, "") else raw
    if source in (None, ""):
        return None
    text = str(source).replace(",", "").replace("，", "").strip()
    factor = 10000.0 if "万" in text else 1.0
    match = NUMBER_RE.search(text)
    if match is None:
        return None
    amount = round(float(match.group()) * factor, 2)
    return amount if amount >= 0 else None


def normalize_count(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return int(value) if value.is_integer() and value >= 0 else None
    match = COUNT_RE.search(str(value).replace(",", ""))
    if match is None:
        return None
    return int(match.group())


def _evidence(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if raw is None:
        return {}
    return {"value": raw}


def _as_page(value: Any, page_count: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        page = int(value)
    except (TypeError, ValueError):
        return None
    return page if 1 <= page <= page_count else None


def _as_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    return min(1.0, max(0.0, confidence))


def _alternatives(item: dict, value: Any) -> list[str]:
    result: list[str] = []
    candidates = list(item.get("alternatives") or []) + [value]
    for candidate in candidates:
        if candidate in (None, ""):
            continue
        text = str(candidate).strip()
        if text and text not in result:
            result.append(text)
    return result


def _check_field(key: str, item: dict, page_count: int) -> dict:
    value = item.get("value")
    raw = item.get("raw")
    page = _as_page(item.get("page"), page_count)
    confidence = _as_confidence(item.get("confidence"))
    entry = {
        "value": value,
        "raw": raw if raw is not None else value,
        "page": page,
        "status": "ok",
        "confidence": confidence,
        "alternatives": [],
    }

    status = "ok"
    if value in (None, ""):
        status = "missing"
        entry["value"] = None
    else:
        if key == "name":
            text = str(value).strip()
            entry["value"] = text
            if not 2 <= len(text) <= 20:
                status = "uncertain"
        elif key == "id_type":
            text = str(value).strip()
            entry["value"] = text
            if text not in ID_TYPES:
                status = "uncertain"
        elif key == "id_number":
            text = clean_id_number(value)
            entry["value"] = text
            if not text or not id_checksum_ok(text):
                status = "uncertain"
        elif key == "report_id":
            entry["value"] = str(value).strip()
        elif key == "report_time":
            normalized = normalize_date(value if value not in (None, "") else raw)
            entry["value"] = normalized
            if normalized is None:
                status = "uncertain"
        elif key in ("credit_account_count", "overdue_account_count",
                     "query_record_count", "guarantee_count"):
            count = normalize_count(value)
            entry["value"] = count
            if count is None:
                status = "uncertain"
        elif key == "overdue_amount":
            amount = normalize_amount(value, raw)
            entry["value"] = amount
            if amount is None:
                status = "uncertain"

    alternatives = _alternatives(item, entry["value"])
    if len(alternatives) > 1:
        entry["value"] = None
        entry["alternatives"] = alternatives
        status = "uncertain"

    if status == "ok" and page is None:
        # 规格 S5：可标 ok 的字段必须有可定位页码
        status = "uncertain"

    entry["status"] = status
    return entry


def _dig(data: dict, *keys: str) -> Any:
    current: Any = data
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _merge_conflict(fields: dict, key: str, values: list, warnings: list[str]) -> None:
    merged: list[str] = []
    for value in values:
        if value in (None, ""):
            continue
        text = str(value).strip()
        if text and text not in merged:
            merged.append(text)
    for existing in fields[key].get("alternatives") or []:
        if existing not in merged:
            merged.append(existing)
    if len(merged) < 2:
        return
    fields[key]["value"] = None
    fields[key]["status"] = "uncertain"
    fields[key]["alternatives"] = merged
    warnings.append(f"{FIELD_LABELS[key]}存在冲突值：{' / '.join(merged)}")


def validate_fields(
    evidence: dict, page_count: int, report: dict
) -> tuple[dict[str, dict], list[str]]:
    """返回 10 个核心字段的校验结果与警告。"""
    warnings: list[str] = []
    fields = {
        key: _check_field(key, _evidence(evidence.get(key)), page_count)
        for key in CORE_FIELDS
    }

    # 同名/同证件号在报告不同位置出现，取值不一致
    _merge_conflict(
        fields,
        "name",
        [
            fields["name"]["value"],
            _dig(report, "report_meta", "subject_name"),
            _dig(report, "personal_info", "name"),
        ],
        warnings,
    )
    _merge_conflict(
        fields,
        "id_number",
        [
            fields["id_number"]["value"],
            _dig(report, "report_meta", "id_number"),
            _dig(report, "personal_info", "id_number"),
        ],
        warnings,
    )

    account_count = fields["credit_account_count"]["value"]
    overdue_count = fields["overdue_account_count"]["value"]
    if account_count is not None and overdue_count is not None:
        if overdue_count > account_count:
            fields["overdue_account_count"]["status"] = "uncertain"
            warnings.append("逾期账户数大于信贷账户总数")

    details = report.get("credit_details") or []
    if account_count is not None and isinstance(details, list):
        if account_count != len(details):
            fields["credit_account_count"]["status"] = "uncertain"
            warnings.append(
                f"信贷账户数 {account_count} 与明细条数 {len(details)} 不一致"
            )

    query_records = report.get("query_records") or []
    query_count = fields["query_record_count"]["value"]
    if query_count is not None and isinstance(query_records, list):
        if query_count != len(query_records):
            fields["query_record_count"]["status"] = "uncertain"
            warnings.append(
                f"查询记录条数 {query_count} 与查询明细条数 {len(query_records)} 不一致"
            )

    guarantee_count = fields["guarantee_count"]["value"]
    if guarantee_count is not None and isinstance(details, list):
        guarantee_details = sum(
            1
            for item in details
            if isinstance(item, dict) and "担保" in str(item.get("business_type", ""))
        )
        if guarantee_count != guarantee_details:
            fields["guarantee_count"]["status"] = "uncertain"
            warnings.append(
                f"担保笔数 {guarantee_count} 与担保明细条数 {guarantee_details} 不一致"
            )

    return fields, warnings
