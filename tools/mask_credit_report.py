"""真实征信报告脱敏工具：黑框覆盖直接身份信息，只输出计数，不打印原值。

用法：
    python tools/mask_credit_report.py --input 原报告.pdf --output 脱敏.pdf

脱敏类别：姓名、证件号码、手机号、报告编号、通讯地址、户籍地址、工作单位、
电子邮箱、配偶姓名、12 位以上长数字。机构名称、金额、日期保留。
"""

import argparse
import re
from pathlib import Path

import pymupdf

ID_RE = re.compile(r"\d{17}[\dXx]")
PHONE_RE = re.compile(r"1[3-9]\d{9}")
LONG_DIGITS_RE = re.compile(r"\d{12,}")
LABEL_RE = re.compile(
    r"^(姓名|证件号码|手机号码|报告编号|通讯地址|户籍地址|工作单位|电子邮箱|配偶姓名)"
    r"\s*[:：]?\s*(.+)$"
)


def collect_page(page_text: str) -> tuple[set[str], set[str]]:
    values: set[str] = set()
    names: set[str] = set()
    values.update(ID_RE.findall(page_text))
    values.update(PHONE_RE.findall(page_text))
    values.update(LONG_DIGITS_RE.findall(page_text))
    for line in page_text.splitlines():
        match = LABEL_RE.match(line.strip())
        if not match:
            continue
        label, value = match.group(1), match.group(2).strip()
        if label == "证件类型" or len(value) < 2:
            continue
        values.add(value)
        if label in ("姓名", "配偶姓名") and 2 <= len(value) <= 4:
            names.add(value)
    return {value for value in values if len(value) >= 2}, names


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    doc = pymupdf.open(args.input)
    per_page: list[set[str]] = []
    all_names: set[str] = set()
    for page in doc:
        values, names = collect_page(page.get_text())
        per_page.append(values)
        all_names |= names

    total = 0
    for index, page in enumerate(doc):
        for value in set(per_page[index]) | all_names:
            for rect in page.search_for(value):
                page.add_redact_annot(rect, fill=(0, 0, 0))
                total += 1
        page.apply_redactions()
    pages = doc.page_count
    doc.set_metadata({})
    doc.save(args.output, garbage=4, deflate=True)
    doc.close()

    check = pymupdf.open(args.output)
    masked_text = "\n".join(page.get_text() for page in check)
    check.close()

    source = pymupdf.open(args.input)
    original_values: set[str] = set()
    for page in source:
        values, _names = collect_page(page.get_text())
        original_values |= values
    source.close()

    leaked = [value for value in original_values if value in masked_text]
    leftover_names = re.findall(
        r"姓名[ \t\u3000]*[:：]?[ \t\u3000]*([\u4e00-\u9fa5]{2,4})", masked_text
    )
    print("pages", pages)
    print("masked_rects", total)
    print("original_sensitive_values", len(original_values))
    print("leaked_values", len(leaked))
    print("leftover_name_lines", len(leftover_names))
    print(
        "remaining_id_or_phone",
        len(ID_RE.findall(masked_text)) + len(PHONE_RE.findall(masked_text)),
    )
    print("output", args.output)
    return 0 if not leaked and not leftover_names else 1


if __name__ == "__main__":
    raise SystemExit(main())
