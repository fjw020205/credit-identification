"""日志初始化与脱敏。

规则：任何日志、审计、错误信息里都不允许出现完整证件号与手机号。
这里做第一道兜底：统一在日志出口把敏感串替换成带星号的形式。
"""

import logging
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

# 18 位身份证：保留前 6 位和后 4 位（最后一位可能是 X）
ID_CARD_RE = re.compile(r"(?<!\d)(\d{6})(\d{8})(\d{3}[\dXx])(?![\dXx])")
# 11 位手机号：保留前 3 位和后 4 位
PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)(\d{4})(\d{4})(?!\d)")
# 16–19 位银行卡号：保留前 4 位和后 4 位；已打码的串（含 *）不再重复处理
BANK_CARD_RE = re.compile(r"(?<![\d*])(\d{4})(\d{8,11})(\d{4})(?!\d)")


def mask_text(text: str) -> str:
    """把文本中的完整证件号、手机号、卡号替换为脱敏形式。"""
    text = ID_CARD_RE.sub(lambda m: f"{m.group(1)}********{m.group(3)}", text)
    text = PHONE_RE.sub(lambda m: f"{m.group(1)}****{m.group(3)}", text)
    text = BANK_CARD_RE.sub(lambda m: f"{m.group(1)}********{m.group(3)}", text)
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


def setup_logging(
    level: int = logging.INFO,
    log_file: Path | None = None,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 5,
) -> None:
    """幂等地初始化根日志，并给 uvicorn 自己的 logger 也挂上脱敏过滤器。

    传入 log_file 时同时写一份滚动文件日志：单文件超过 max_bytes 自动切分，
    最多保留 backup_count 份历史文件（recognition.log.1 …）。
    """
    global _CONFIGURED
    if not _CONFIGURED:
        formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(formatter)
        root = logging.getLogger()
        root.setLevel(level)
        root.addHandler(handler)
        _CONFIGURED = True

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        target = str(log_file.resolve())
        root = logging.getLogger()
        exists = any(
            isinstance(h, RotatingFileHandler) and str(Path(h.baseFilename).resolve()) == target
            for h in root.handlers
        )
        if not exists:
            file_handler = RotatingFileHandler(
                log_file,
                maxBytes=max_bytes,
                backupCount=backup_count,
                encoding="utf-8",
            )
            file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
            file_handler.addFilter(_FILTER)
            root.addHandler(file_handler)

    # uvicorn 的 logger 默认 propagate=False，需要单独挂
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "fastapi"):
        logger = logging.getLogger(name)
        if _FILTER not in logger.filters:
            logger.addFilter(_FILTER)

    # httpx 在 INFO 级别会打印完整 URL，第三方接口的 access_token 会因此落盘
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
