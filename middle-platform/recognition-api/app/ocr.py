"""OCR 供应商适配。

统一接口：`ocr_pages(pdf_path, page_numbers) -> {页码: 文本}`。

- `baidu`：百度 OCR 云端（默认）。缺密钥、鉴权失败、超时、无结果统一抛
  `OCR_FAILED`，绝不返回空文本冒充成功。
- `local`：RapidOCR 本地。未安装或识别失败同样抛 `OCR_FAILED`。

只把需要 OCR 的页渲染成图片送识别，不整份 PDF 外发。
"""

import base64
import logging
import time
from pathlib import Path
from typing import Protocol

import httpx
import pymupdf

from .config import Settings
from .errors import ApiError

logger = logging.getLogger(__name__)

_BAIDU_TOKEN_URL = "https://aip.baidubce.com/oauth/2.0/token"
_BAIDU_OCR_URL = "https://aip.baidubce.com/rest/2.0/ocr/v1/accurate_basic"
_RENDER_DPI = 200
_TIMEOUT_SECONDS = 30.0
_MAX_IMAGE_BYTES = 4 * 1024 * 1024
# 百度 OCR 要求 PDF base64 后不超过 10MB
_MAX_PDF_BASE64_BYTES = 10 * 1024 * 1024
# 百度 token 失效错误码
_BAIDU_TOKEN_ERRORS = {"110", "111"}


class OCRProvider(Protocol):
    name: str

    def ocr_pages(self, pdf_path: Path, page_numbers: list[int]) -> dict[int, str]: ...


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
        if not self._api_key or not self._secret_key:
            raise ApiError("OCR_FAILED", "未配置百度 OCR 密钥，无法识别扫描页")
        images = _render_pages(pdf_path, page_numbers)
        result: dict[int, str] = {}
        for number, image in images.items():
            text = self._ocr_image(image)
            if not text:
                raise ApiError("OCR_FAILED", f"第 {number} 页 OCR 无结果")
            result[number] = text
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

    def _ocr_image(self, image: bytes) -> str:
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

            words = data.get("words_result") or []
            return "\n".join(item.get("words", "") for item in words).strip()

        raise ApiError("OCR_FAILED", "百度 OCR 请求失败或超时") from last_error


class LocalOCRProvider:
    name = "local"

    def ocr_pages(self, pdf_path: Path, page_numbers: list[int]) -> dict[int, str]:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError:
            raise ApiError(
                "OCR_FAILED", "本地 OCR 未安装（rapidocr_onnxruntime），无法识别扫描页"
            ) from None

        import numpy as np

        result: dict[int, str] = {}
        try:
            engine = RapidOCR()
            with pymupdf.open(stream=pdf_path.read_bytes(), filetype="pdf") as doc:
                for number in page_numbers:
                    pixmap = doc.load_page(number - 1).get_pixmap(dpi=_RENDER_DPI)
                    image = np.frombuffer(
                        pixmap.samples, dtype=np.uint8
                    ).reshape(pixmap.height, pixmap.width, pixmap.n)
                    lines, _ = engine(image)
                    text = "\n".join(item[1] for item in (lines or [])).strip()
                    if not text:
                        raise ApiError("OCR_FAILED", f"第 {number} 页 OCR 无结果")
                    result[number] = text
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
