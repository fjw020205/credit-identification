"""PDF 解析：页数校验与逐页文本/坐标提取。

文本少于阈值的页视为扫描页，交给 OCR（见 `ocr.py`）。
"""

import json
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .errors import ApiError


@dataclass(frozen=True)
class PageText:
    """一页的抽取结果；page 从 1 开始，bbox 是文本块坐标的 JSON 字符串。"""

    page: int
    text: str
    bbox: str | None


def _open(path: Path):
    """用字节流打开，避免 Windows 上损坏文件仍占用句柄导致后续删不掉。"""
    return pymupdf.open(stream=path.read_bytes(), filetype="pdf")


def inspect_pdf(path: Path) -> int:
    """返回页数；无法解析或加密时抛 ApiError。"""
    try:
        with _open(path) as doc:
            if doc.needs_pass:
                raise ApiError("FILE_CORRUPT", "PDF 已加密，无法处理")
            page_count = doc.page_count
    except ApiError:
        raise
    except Exception:
        raise ApiError("FILE_CORRUPT", "PDF 无法解析") from None

    if page_count <= 0:
        raise ApiError("FILE_CORRUPT", "PDF 没有可用页面")
    return page_count


def extract_pages(path: Path) -> list[PageText]:
    """逐页抽取文本与文本块坐标；解析失败抛 FILE_CORRUPT。"""
    try:
        with _open(path) as doc:
            if doc.needs_pass:
                raise ApiError("FILE_CORRUPT", "PDF 已加密，无法处理")
            pages = [_read_page(page, index + 1) for index, page in enumerate(doc)]
    except ApiError:
        raise
    except Exception:
        raise ApiError("FILE_CORRUPT", "PDF 无法解析") from None

    if not pages:
        raise ApiError("FILE_CORRUPT", "PDF 没有可用页面")
    return pages


def _read_page(page, number: int) -> PageText:
    text = page.get_text("text").strip()
    # blocks 每项为 (x0, y0, x1, y1, text, block_no, block_type)，只取文本块坐标
    boxes = [list(block[:4]) for block in page.get_text("blocks") if block[6] == 0]
    bbox = json.dumps(boxes, ensure_ascii=False) if boxes else None
    return PageText(page=number, text=text, bbox=bbox)


def needs_ocr(page: PageText, min_chars: int) -> bool:
    """可抽取文本太少，说明是扫描页。"""
    return len(page.text) < min_chars
