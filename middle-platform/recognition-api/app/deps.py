"""请求依赖：配置与调用方身份。

MVP 阶段身份由壳传入 `X-User-Id`；若配置了 `API_KEY`，同时要求 `X-Api-Key` 匹配。
"""

import secrets

from fastapi import Header, Request

from .config import Settings
from .errors import ApiError


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def require_user(
    request: Request,
    x_user_id: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> str:
    cfg: Settings = request.app.state.settings
    if cfg.api_key is not None:
        expected = cfg.api_key.get_secret_value()
        if expected and (
            not x_api_key or not secrets.compare_digest(x_api_key, expected)
        ):
            raise ApiError("UNAUTHORIZED", "调用凭证无效")
    user_id = (x_user_id or "").strip()
    if not user_id:
        raise ApiError("UNAUTHORIZED", "缺少用户标识")
    return user_id
