"""DeepSeek 调用（OpenAI 兼容 chat completions）。

只做一件事：把系统提示词和用户提示词发出去，把返回内容解析成 dict。
超时/网络错误重试 1 次；鉴权失败不重试。密钥只从配置读取，不写日志。
"""

import json
import logging
import re
import time
from typing import Protocol

import httpx

from .errors import ApiError

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 90.0
_MAX_TOKENS = 8192
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$")


class LLMClient(Protocol):
    def complete_json(self, system_prompt: str, user_prompt: str) -> dict: ...


class DeepSeekClient:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._client = client
        self.last_usage: dict | None = None
        self.usage_totals: dict = {
            "model": model,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "latency_ms": 0,
        }

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict:
        started = time.monotonic()
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0,
            "max_tokens": _MAX_TOKENS,
            "stream": False,
            # deepseek-flash 默认开启思考，reasoning token 会吃满输出上限、content 为空；
            # 抽取任务不需要思考过程，关掉后输出稳定且更省 token。
            "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
        }
        try:
            resp = self._post(payload)
        except ApiError:
            raise
        except Exception as exc:
            raise ApiError("LLM_TIMEOUT", "模型请求失败或超时") from exc

        if resp.status_code in (401, 403):
            raise ApiError("LLM_AUTH_FAILED", "模型鉴权失败，请检查密钥")
        if resp.status_code >= 400:
            raise ApiError("LLM_TIMEOUT", f"模型返回 HTTP {resp.status_code}")

        try:
            body = resp.json()
            choice = body["choices"][0]
            content = choice["message"]["content"]
        except Exception as exc:
            raise ApiError("LLM_TIMEOUT", "模型响应结构异常") from exc

        usage = body.get("usage") or {}
        self.last_usage = {
            "model": self._model,
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "latency_ms": int((time.monotonic() - started) * 1000),
        }
        for key in ("prompt_tokens", "completion_tokens", "latency_ms"):
            self.usage_totals[key] += self.last_usage[key]
        if choice.get("finish_reason") == "length":
            logger.warning("模型输出被截断（finish_reason=length）")
        return _parse_json(content)

    def _post(self, payload: dict) -> httpx.Response:
        url = f"{self._base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {self._api_key}"}
        if self._client is not None:
            return self._client.post(url, headers=headers, json=payload)
        return httpx.post(url, headers=headers, json=payload, timeout=_TIMEOUT_SECONDS)


def _parse_json(content: str) -> dict:
    """兼容 Markdown 围栏和 JSON 前后的解释文字；解析失败按超时类错误处理。"""
    text = _FENCE_RE.sub("", (content or "").strip())
    data = _try_parse(text)
    if data is None:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            data = _try_parse(text[start : end + 1])
    if data is None:
        raise ApiError("LLM_TIMEOUT", "模型输出不是合法 JSON")
    if not isinstance(data, dict):
        raise ApiError("LLM_TIMEOUT", "模型输出不是 JSON 对象")
    return data


def _try_parse(text: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None
