"""日志脱敏：证件号、手机号不得完整出现在日志里。"""

import io
import logging

from app.logging_setup import SensitiveDataFilter, mask_text, setup_logging


def test_mask_id_card_keeps_head_and_tail():
    assert mask_text("证件号 110101199001011234 已读取") == "证件号 110101********1234 已读取"


def test_mask_phone():
    assert mask_text("手机 13812345678") == "手机 138****5678"


def test_mask_multiple_and_plain_text():
    text = "110101199001011234 / 13900001111"
    assert mask_text(text) == "110101********1234 / 139****1111"
    assert mask_text("没有敏感信息") == "没有敏感信息"


def test_log_filter_rewrites_message():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger("test.masking")
    logger.propagate = False
    logger.setLevel(logging.INFO)
    logger.handlers = [handler]
    logger.addFilter(SensitiveDataFilter())

    logger.info("上传成功，身份证=%s，手机=%s", "110101199001011234", "13900001111")
    output = stream.getvalue()

    assert "110101199001011234" not in output
    assert "13900001111" not in output
    assert "110101********1234" in output
    assert "139****1111" in output

    logger.handlers = []
    logger.filters = []


def test_httpx_url_with_access_token_not_logged_at_info():
    # httpx 的 INFO 日志会带完整 URL，百度的 access_token 就在 URL 里
    setup_logging()
    assert logging.getLogger("httpx").level >= logging.WARNING
    assert logging.getLogger("httpcore").level >= logging.WARNING
