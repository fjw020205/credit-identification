"""聊天侧 PII 打码：证件号、手机号、16–19 位卡号。

只处理文本与嵌套结构，金额、日期、页码保持原样。
"""

import re
from typing import Any

_ID_PATTERN = re.compile(r"(?<!\d)(\d{6})(\d{8})(\d{3}[\dXx])(?!\d)")
_PHONE_PATTERN = re.compile(r"(?<!\d)(1[3-9]\d)(\d{4})(\d{4})(?!\d)")
_CARD_PATTERN = re.compile(r"(?<![\d*])(\d{4})(\d{8,11})(\d{4})(?!\d)")


def mask_text(text: str) -> str:
    """对单段文本打码；已打码的片段不会再次匹配。"""
    if not text:
        return text
    text = _ID_PATTERN.sub(
        lambda m: f"{m.group(1)}********{m.group(3)}", text
    )
    text = _PHONE_PATTERN.sub(
        lambda m: f"{m.group(1)}****{m.group(3)}", text
    )
    text = _CARD_PATTERN.sub(
        lambda m: f"{m.group(1)}********{m.group(3)}", text
    )
    return text


def mask_pii(value: Any) -> Any:
    """递归打码 dict/list/tuple 中的字符串。"""
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, dict):
        return {key: mask_pii(item) for key, item in value.items()}
    if isinstance(value, list):
        return [mask_pii(item) for item in value]
    if isinstance(value, tuple):
        return tuple(mask_pii(item) for item in value)
    return value
