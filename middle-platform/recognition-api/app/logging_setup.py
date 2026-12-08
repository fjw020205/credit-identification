"""日志初始化与脱敏。

规则：任何日志、审计、错误信息里都不允许出现完整证件号与手机号。
这里做第一道兜底：统一在日志出口把敏感串替换成带星号的形式。
"""

import logging
import re
import sys

# 18 位身份证：保留前 6 位和后 4 位（最后一位可能是 X）
ID_CARD_RE = re.compile(r"(?<!\d)(\d{6})(\d{8})(\d{3}[\dXx])(?![\dXx])")
# 11 位手机号：保留前 3 位和后 4 位
PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)(\d{4})(\d{4})(?!\d)")


def mask_text(text: str) -> str:
    """把文本中的完整证件号、手机号替换为脱敏形式。"""
    text = ID_CARD_RE.sub(lambda m: f"{m.group(1)}********{m.group(3)}", text)
    text = PHONE_RE.sub(lambda m: f"{m.group(1)}****{m.group(3)}", text)
    return text


class SensitiveDataFilter(logging.Filter):
    """在日志真正被格式化前改写消息内容。"""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # 消息格式化本身有异常时不吞日志
            return True
        masked = mask_text(message)
        if masked != message:
            record.msg = masked
            record.args = ()
        return True


_FILTER = SensitiveDataFilter()
_CONFIGURED = False


def setup_logging(level: int = logging.INFO) -> None:
    """幂等地初始化根日志，并给 uvicorn 自己的 logger 也挂上脱敏过滤器。"""
    global _CONFIGURED
    if not _CONFIGURED:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        )
        root = logging.getLogger()
        root.setLevel(level)
        root.addHandler(handler)
        _CONFIGURED = True

    # uvicorn 的 logger 默认 propagate=False，需要单独挂
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "fastapi"):
        logger = logging.getLogger(name)
        if _FILTER not in logger.filters:
            logger.addFilter(_FILTER)

    # httpx 在 INFO 级别会打印完整 URL，第三方接口的 access_token 会因此落盘
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
