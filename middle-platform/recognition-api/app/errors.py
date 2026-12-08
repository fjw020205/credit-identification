"""统一错误码与错误响应。

错误码与规格保持一致；HTTP 状态只做映射，不另造语义。
"""

from fastapi import Request
from fastapi.responses import JSONResponse

ERROR_STATUS = {
    "UNAUTHORIZED": 401,
    "NOT_FOUND": 404,
    "FILE_TYPE_INVALID": 400,
    "FILE_CORRUPT": 400,
    "FILE_TOO_LARGE": 413,
    "PAGE_LIMIT_EXCEEDED": 413,
    "TASK_IN_PROGRESS": 429,
    "INVALID_INPUT": 422,
    "OCR_FAILED": 502,
    "LLM_TIMEOUT": 502,
    "LLM_AUTH_FAILED": 502,
    "TASK_TIMEOUT": 504,
}


class ApiError(Exception):
    def __init__(self, code: str, message: str, status: int | None = None) -> None:
        self.code = code
        self.message = message
        self.status = status or ERROR_STATUS.get(code, 400)
        super().__init__(message)


async def api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        {"error_code": exc.code, "message": exc.message},
        status_code=exc.status,
    )
