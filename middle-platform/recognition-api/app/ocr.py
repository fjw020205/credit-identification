"""OCR 供应商适配。

统一接口：`ocr_pages(pdf_path, page_numbers) -> {页码: 文本}`。

- `baidu`：百度 OCR 云端（默认）。缺密钥、鉴权失败、超时、无结果统一抛
  `OCR_FAILED`，绝不返回空文本冒充成功。
- `local`：RapidOCR 本地。未安装或识别失败同样抛 `OCR_FAILED`。

只把需要 OCR 的页渲染成图片送识别，不整份 PDF 外发。
"""

import base64
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Protocol

import httpx
import pymupdf

from .config import Settings
from .errors import ApiError

logger = logging.getLogger(__name__)

_BAIDU_TOKEN_URL = "https://aip.baidubce.com/oauth/2.0/token"
_BAIDU_OCR_URL = "https://aip.baidubce.com/rest/2.0/ocr/v1/accurate"
_RENDER_DPI = 200
_TIMEOUT_SECONDS = 30.0
_MAX_IMAGE_BYTES = 4 * 1024 * 1024
# 百度 OCR 要求 PDF base64 后不超过 10MB
_MAX_PDF_BASE64_BYTES = 10 * 1024 * 1024
# 百度 token 失效错误码
_BAIDU_TOKEN_ERRORS = {"110", "111"}


@dataclass(frozen=True)
class OCRLine:
    """一行 OCR 结果：文本 + 置信度 + 可选坐标。"""

    page: int
    line_no: int
    text: str
    confidence: float | None = None
    left: float | None = None
    top: float | None = None
    width: float | None = None
    height: float | None = None


@dataclass(frozen=True)
class OCRPageResult:
    """单页 OCR 结果：排版后的整页文本 + 逐行明细。"""

    text: str
    lines: list[OCRLine] = field(default_factory=list)


class OCRProvider(Protocol):
    name: str

    def ocr_pages(self, pdf_path: Path, page_numbers: list[int]) -> dict[int, str]: ...


# 低于该置信度的行进入人工复核清单，与结果页标红阈值保持一致
LOW_CONFIDENCE_THRESHOLD = 0.9
# 数字串里常见的 OCR 混淆字符；只在这些字符出现在数字串里时才改写
_DIGIT_CONFUSIONS = {
    "O": "0",
    "o": "0",
    "D": "0",
    "l": "1",
    "I": "1",
    "|": "1",
    "Z": "2",
    "z": "2",
    "S": "5",
    "s": "5",
    "G": "6",
    "b": "6",
    "B": "8",
    "q": "9",
}
# 候选 token：字母数字开头，允许数字里常见的分隔符
_TOKEN_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z.,:/%-]*")
# 一个 token 里允许被改写的字符占比上限，超过说明它不是数字串
_MAX_CONFUSION_RATIO = 0.4


@dataclass(frozen=True)
class ReviewLine:
    """一条待人工复核的 OCR 行：低置信度 + 可选的规则纠错建议。"""

    page: int
    line_no: int
    text: str
    confidence: float | None
    suggested_text: str | None
    reason: str


def _fix_token(token: str) -> str | None:
    """把"数字串里混入易混字母"的 token 纠正成数字，其余情况一律不动。"""
    letters = [char for char in token if char in _DIGIT_CONFUSIONS]
    if not letters:
        return None
    if not any(char.isdigit() for char in token):
        return None
    if len(letters) / len(token) > _MAX_CONFUSION_RATIO:
        return None
    fixed = "".join(_DIGIT_CONFUSIONS.get(char, char) for char in token)
    return fixed if fixed != token else None


def correct_low_confidence(text: str) -> tuple[str | None, str | None]:
    """对低置信度行按数字上下文纠正易混字符；没有可纠正内容返回 (None, None)。

    只改"本来就该是数字"的 token，正文、机构名、日期格式一律不碰，
    所以纠错结果作为建议值展示，不直接覆盖原文。
    """
    pieces: list[str] = []
    cursor = 0
    replaced: list[str] = []
    for match in _TOKEN_RE.finditer(text):
        fixed = _fix_token(match.group(0))
        if fixed is None:
            continue
        pieces.append(text[cursor : match.start()])
        pieces.append(fixed)
        cursor = match.end()
        replaced.append(f"{match.group(0)}→{fixed}")
    if not replaced:
        return None, None
    pieces.append(text[cursor:])
    reason = "数字串含易混字符（" + "、".join(replaced[:3]) + "），已给出数字修正"
    return "".join(pieces), reason


def review_line(
    page: int, line_no: int, text: str, confidence: float | None
) -> ReviewLine | None:
    """判断某行是否需要人工复核；置信度缺失或达标时返回 None。"""
    if confidence is None or confidence >= LOW_CONFIDENCE_THRESHOLD:
        return None
    suggested, correction = correct_low_confidence(text)
    reason = (
        f"OCR 置信度 {round(confidence * 100)}% "
        f"低于 {int(LOW_CONFIDENCE_THRESHOLD * 100)}%"
    )
    if correction:
        reason = f"{reason}；{correction}"
    return ReviewLine(
        page=page,
        line_no=line_no,
        text=text,
        confidence=confidence,
        suggested_text=suggested,
        reason=reason,
    )


def build_review(lines: Iterable) -> list[ReviewLine]:
    """从 OCR 逐行明细里筛出待复核行；OCRLine 与 StoredOCRLine 都能传。"""
    result: list[ReviewLine] = []
    for line in lines:
        item = review_line(line.page, line.line_no, line.text, line.confidence)
        if item is not None:
            result.append(item)
    return result


def review_warning(items: list[ReviewLine]) -> str | None:
    """待复核行汇总成一条识别提示；没有低置信度行时不产生告警。"""
    if not items:
        return None
    corrected = sum(1 for item in items if item.suggested_text)
    detail = f"，其中 {corrected} 行已给出数字修正建议" if corrected else ""
    return (
        f"{len(items)} 行 OCR 文本置信度低于 "
        f"{int(LOW_CONFIDENCE_THRESHOLD * 100)}%，已列入人工复核{detail}"
    )


def _as_float(value) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _baidu_lines(blocks: list[dict], page: int) -> list[OCRLine]:
    """把百度 words_result 转成逐行明细；置信度取 probability.average。"""
    lines: list[OCRLine] = []
    for block in blocks:
        text = str(block.get("words") or "").strip()
        if not text:
            continue
        probability = block.get("probability") or {}
        location = block.get("location") or {}
        lines.append(
            OCRLine(
                page=page,
                line_no=len(lines) + 1,
                text=text,
                confidence=_as_float(probability.get("average")),
                left=_as_float(location.get("left")),
                top=_as_float(location.get("top")),
                width=_as_float(location.get("width")),
                height=_as_float(location.get("height")),
            )
        )
    return lines


def _box_bounds(box) -> tuple[float | None, float | None, float | None, float | None]:
    """RapidOCR 的四点多边形转成 left/top/width/height。"""
    try:
        points = [(float(point[0]), float(point[1])) for point in box]
    except (TypeError, ValueError, IndexError):
        return None, None, None, None
    if not points:
        return None, None, None, None
    left = min(point[0] for point in points)
    top = min(point[1] for point in points)
    right = max(point[0] for point in points)
    bottom = max(point[1] for point in points)
    return left, top, right - left, bottom - top


def _local_lines(items: list, page: int) -> list[OCRLine]:
    """把 RapidOCR 的 [box, text, score] 转成逐行明细。"""
    lines: list[OCRLine] = []
    for item in items or []:
        try:
            text = str(item[1]).strip()
        except (TypeError, IndexError):
            continue
        if not text:
            continue
        box = item[0] if len(item) > 0 else None
        score = item[2] if len(item) > 2 else None
        left, top, width, height = _box_bounds(box)
        lines.append(
            OCRLine(
                page=page,
                line_no=len(lines) + 1,
                text=text,
                confidence=_as_float(score),
                left=left,
                top=top,
                width=width,
                height=height,
            )
        )
    return lines


def ocr_detailed(
    provider: OCRProvider, pdf_path: Path, page_numbers: list[int]
) -> dict[int, OCRPageResult]:
    """优先取逐行明细；旧 provider 只实现 ocr_pages 时降级为无置信度明细。"""
    detailed = getattr(provider, "ocr_pages_detailed", None)
    if callable(detailed):
        return detailed(pdf_path, page_numbers)
    return {
        number: OCRPageResult(text=text)
        for number, text in provider.ocr_pages(pdf_path, page_numbers).items()
    }


def _layout_text(blocks: list[dict]) -> str:
    """把 OCR 的逐行结果按坐标还原成阅读顺序。

    同一水平行的多个单元格用 " | " 分隔，列间距小的片段用空格连接；
    这样表格行不会被拆成一行一个单元格。
    """
    items: list[tuple[float, float, float, float, str]] = []
    for block in blocks:
        text = str(block.get("words") or "").strip()
        location = block.get("location") or {}
        if not text:
            continue
        items.append(
            (
                float(location.get("top") or 0),
                float(location.get("left") or 0),
                float(location.get("width") or 0),
                float(location.get("height") or 0),
                text,
            )
        )
    if not items:
        return ""

    # 没有坐标信息时保持原顺序，避免把两行正文误并成一行
    has_coords = all(
        (block.get("location") or {}).get("top") is not None
        and (block.get("location") or {}).get("left") is not None
        for block in blocks
        if str(block.get("words") or "").strip()
    )
    if not has_coords:
        return "\n".join(item[4] for item in items)

    heights = sorted(height for _top, _left, _width, height, _text in items if height > 0)
    tolerance = max(6.0, (heights[len(heights) // 2] if heights else 12.0) * 0.6)

    items.sort(key=lambda item: (item[0], item[1]))
    rows: list[dict] = []
    for top, left, width, height, text in items:
        center = top + height / 2
        cell = {"left": left, "right": left + width, "height": height, "text": text}
        if rows and abs(center - rows[-1]["center"]) <= tolerance:
            row = rows[-1]
            row["cells"].append(cell)
            row["center"] = (row["center"] * (len(row["cells"]) - 1) + center) / len(
                row["cells"]
            )
        else:
            rows.append({"center": center, "cells": [cell]})

    lines: list[str] = []
    for row in rows:
        cells = sorted(row["cells"], key=lambda cell: cell["left"])
        parts: list[str] = []
        previous_right: float | None = None
        for cell in cells:
            if previous_right is not None:
                gap = cell["left"] - previous_right
                parts.append(" | " if gap > max(8.0, cell["height"] * 0.8) else " ")
            parts.append(cell["text"])
            previous_right = max(previous_right or 0.0, cell["right"])
        lines.append("".join(parts).strip())
    return "\n".join(line for line in lines if line)


class BaiduOCRProvider:
    name = "baidu"

    def __init__(
        self,
        api_key: str | None,
        secret_key: str | None,
        client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self._secret_key = secret_key
        self._client = client
        self._token: str | None = None
        self._token_expires_at = 0.0

    def ocr_pages(self, pdf_path: Path, page_numbers: list[int]) -> dict[int, str]:
        pages = self.ocr_pages_detailed(pdf_path, page_numbers)
        return {number: page.text for number, page in pages.items()}

    def ocr_pages_detailed(
        self, pdf_path: Path, page_numbers: list[int]
    ) -> dict[int, OCRPageResult]:
        if not self._api_key or not self._secret_key:
            raise ApiError("OCR_FAILED", "未配置百度 OCR 密钥，无法识别扫描页")
        images = _render_pages(pdf_path, page_numbers)
        result: dict[int, OCRPageResult] = {}
        for number, image in images.items():
            blocks = self._image_blocks(image)
            text = _layout_text(blocks).strip()
            if not text:
                raise ApiError("OCR_FAILED", f"第 {number} 页 OCR 无结果")
            result[number] = OCRPageResult(
                text=text, lines=_baidu_lines(blocks, number)
            )
        return result

    def ocr_pdf_json(
        self, pdf_path: Path, page_numbers: list[int]
    ) -> dict[int, dict]:
        """按页调用 PDF 识别，返回带 probability / location 的原始 JSON。

        每页单独请求（pdf_file_num），整份 PDF 会重复上传，页数多时耗流量。
        """
        if not self._api_key or not self._secret_key:
            raise ApiError("OCR_FAILED", "未配置百度 OCR 密钥，无法识别扫描页")
        raw = base64.b64encode(pdf_path.read_bytes()).decode("ascii")
        if len(raw) > _MAX_PDF_BASE64_BYTES:
            raise ApiError("OCR_FAILED", "PDF 超过百度 OCR 10MB 限制")

        pages: dict[int, dict] = {}
        for number in page_numbers:
            payload = {
                "pdf_file": raw,
                "pdf_file_num": str(number),
                "probability": "true",
                "detect_direction": "true",
            }
            data = None
            for attempt in range(2):
                try:
                    resp = self._post(
                        _BAIDU_OCR_URL,
                        params={"access_token": self._access_token()},
                        data=payload,
                    )
                    resp.raise_for_status()
                    data = resp.json()
                except ApiError:
                    raise
                except Exception as exc:
                    if attempt == 0:
                        continue
                    raise ApiError("OCR_FAILED", "百度 OCR 请求失败或超时") from exc

                error_code = str(data.get("error_code") or "")
                if error_code:
                    if error_code in _BAIDU_TOKEN_ERRORS and attempt == 0:
                        self._token = None
                        continue
                    raise ApiError("OCR_FAILED", f"百度 OCR 返回错误 {error_code}")
                break
            if data is None:
                raise ApiError("OCR_FAILED", f"第 {number} 页 OCR 无结果")

            blocks = data.get("words_result") or []
            pages[number] = {
                "page": number,
                "direction": data.get("direction"),
                "blocks": [
                    {
                        "words": item.get("words", ""),
                        "probability": item.get("probability") or {},
                        "location": item.get("location") or {},
                    }
                    for item in blocks
                ],
            }
        return pages

    def _post(self, url: str, **kwargs) -> httpx.Response:
        if self._client is not None:
            return self._client.post(url, **kwargs)
        return httpx.post(url, timeout=_TIMEOUT_SECONDS, **kwargs)

    def _access_token(self) -> str:
        if self._token and time.time() < self._token_expires_at:
            return self._token
        try:
            resp = self._post(
                _BAIDU_TOKEN_URL,
                params={
                    "grant_type": "client_credentials",
                    "client_id": self._api_key,
                    "client_secret": self._secret_key,
                },
            )
            data = resp.json()
        except Exception as exc:
            raise ApiError("OCR_FAILED", "百度 OCR 鉴权请求失败") from exc

        token = data.get("access_token")
        if not token:
            raise ApiError("OCR_FAILED", "百度 OCR 鉴权失败，请检查密钥")
        self._token = token
        self._token_expires_at = time.time() + int(data.get("expires_in", 2592000)) - 60
        return token

    def _image_blocks(self, image: bytes) -> list[dict]:
        payload = {
            "image": base64.b64encode(image).decode("ascii"),
            "detect_direction": "true",
        }
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                resp = self._post(
                    _BAIDU_OCR_URL,
                    params={"access_token": self._access_token()},
                    data=payload,
                )
                resp.raise_for_status()
                data = resp.json()
            except ApiError:
                raise
            except Exception as exc:
                last_error = exc
                if attempt == 0:
                    continue
                raise ApiError("OCR_FAILED", "百度 OCR 请求失败或超时") from exc

            error_code = str(data.get("error_code") or "")
            if error_code:
                if error_code in _BAIDU_TOKEN_ERRORS and attempt == 0:
                    self._token = None
                    continue
                raise ApiError("OCR_FAILED", f"百度 OCR 返回错误 {error_code}")

            return data.get("words_result") or []

        raise ApiError("OCR_FAILED", "百度 OCR 请求失败或超时") from last_error


class LocalOCRProvider:
    name = "local"

    def ocr_pages(self, pdf_path: Path, page_numbers: list[int]) -> dict[int, str]:
        pages = self.ocr_pages_detailed(pdf_path, page_numbers)
        return {number: page.text for number, page in pages.items()}

    def ocr_pages_detailed(
        self, pdf_path: Path, page_numbers: list[int]
    ) -> dict[int, OCRPageResult]:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError:
            raise ApiError(
                "OCR_FAILED", "本地 OCR 未安装（rapidocr_onnxruntime），无法识别扫描页"
            ) from None

        import numpy as np

        result: dict[int, OCRPageResult] = {}
        try:
            engine = RapidOCR()
            with pymupdf.open(stream=pdf_path.read_bytes(), filetype="pdf") as doc:
                for number in page_numbers:
                    pixmap = doc.load_page(number - 1).get_pixmap(dpi=_RENDER_DPI)
                    image = np.frombuffer(
                        pixmap.samples, dtype=np.uint8
                    ).reshape(pixmap.height, pixmap.width, pixmap.n)
                    items, _ = engine(image)
                    text = "\n".join(item[1] for item in (items or [])).strip()
                    if not text:
                        raise ApiError("OCR_FAILED", f"第 {number} 页 OCR 无结果")
                    result[number] = OCRPageResult(
                        text=text, lines=_local_lines(items, number)
                    )
        except ApiError:
            raise
        except Exception as exc:
            raise ApiError("OCR_FAILED", "本地 OCR 识别失败") from exc
        return result


def _render_pages(pdf_path: Path, page_numbers: list[int]) -> dict[int, bytes]:
    """只渲染需要识别页，返回 {页码: PNG 字节}。"""
    images: dict[int, bytes] = {}
    try:
        with pymupdf.open(stream=pdf_path.read_bytes(), filetype="pdf") as doc:
            for number in page_numbers:
                page = doc.load_page(number - 1)
                data = page.get_pixmap(dpi=_RENDER_DPI).tobytes("png")
                if len(data) > _MAX_IMAGE_BYTES:
                    raise ApiError(
                        "OCR_FAILED", f"第 {number} 页图像超过 OCR 大小限制"
                    )
                images[number] = data
    except ApiError:
        raise
    except Exception:
        raise ApiError("FILE_CORRUPT", "PDF 页面渲染失败") from None
    return images


def get_provider(settings: Settings) -> OCRProvider:
    if settings.ocr_provider == "baidu":
        return BaiduOCRProvider(
            api_key=(
                settings.baidu_ocr_api_key.get_secret_value()
                if settings.baidu_ocr_api_key
                else None
            ),
            secret_key=(
                settings.baidu_ocr_secret_key.get_secret_value()
                if settings.baidu_ocr_secret_key
                else None
            ),
        )
    return LocalOCRProvider()
