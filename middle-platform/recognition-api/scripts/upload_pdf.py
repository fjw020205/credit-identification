"""上传 PDF → 百度 OCR → DeepSeek 抽取 → 输出结构化 JSON。

识别链路在 recognition-api 内部完成，本脚本只做上传、轮询、取结果：

1. PyMuPDF 逐页抽文本；文本少于 `OCR_MIN_CHARS`（默认 30）的页判为扫描页；
2. 扫描页渲染成图片送百度 OCR（`accurate_basic`）；
3. 版面文本写库并建索引，再按系统提示词 + skill 交 DeepSeek 抽 10 个核心字段、
   做校验位/勾稽/冲突标记。

用法（在 middle-platform\\recognition-api 下执行）：

    .\\.venv\\Scripts\\python.exe scripts\\upload_pdf.py 报告.pdf
    .\\.venv\\Scripts\\python.exe scripts\\upload_pdf.py 报告.pdf --out result.json
    .\\.venv\\Scripts\\python.exe scripts\\upload_pdf.py 报告.pdf --user u1 --timeout 300

退出码：0 成功；1 任务失败；2 参数或文件错误；3 服务不可用。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:8021"
DEFAULT_USER = "cli-uploader"
_POLL_INTERVAL = 1.0
_FINAL_STATUSES = {"succeeded", "failed"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="上传征信报告 PDF 并输出结构化结果")
    parser.add_argument("pdf", type=Path, help="PDF 文件路径")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="recognition-api 地址")
    parser.add_argument("--user", default=DEFAULT_USER, help="X-User-Id，需与后续查询一致")
    parser.add_argument("--api-key", default="", help="中台配置了 API_KEY 时填写")
    parser.add_argument("--timeout", type=float, default=300.0, help="等待处理的秒数")
    parser.add_argument("--out", type=Path, default=None, help="把结果 JSON 写到文件")
    return parser.parse_args(argv)


def headers(user: str, api_key: str) -> dict[str, str]:
    result = {"X-User-Id": user}
    if api_key:
        result["X-Api-Key"] = api_key
    return result


def _fail(message: str, code: int) -> int:
    print(f"[错误] {message}", file=sys.stderr)
    return code


def upload(client: httpx.Client, pdf: Path, user: str, api_key: str) -> str:
    with pdf.open("rb") as fh:
        response = client.post(
            "/v1/jobs",
            files={"file": (pdf.name, fh, "application/pdf")},
            headers=headers(user, api_key),
        )
    if response.status_code >= 400:
        detail = _error_detail(response)
        raise RuntimeError(detail)
    return response.json()["job_id"]


def wait_for_job(client: httpx.Client, job_id: str, user: str, api_key: str, timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    last_progress = -1
    while time.monotonic() < deadline:
        response = client.get(f"/v1/jobs/{job_id}", headers=headers(user, api_key))
        if response.status_code >= 400:
            raise RuntimeError(_error_detail(response))
        body = response.json()
        status = body.get("status")
        progress = int(body.get("progress") or 0)
        if progress != last_progress:
            print(f"[状态] {status} {progress}%", file=sys.stderr)
            last_progress = progress
        if status in _FINAL_STATUSES:
            return body
        time.sleep(_POLL_INTERVAL)
    raise TimeoutError(f"等待超时（{timeout:.0f}s）")


def fetch_report(client: httpx.Client, job_id: str, user: str, api_key: str) -> dict:
    response = client.get(f"/v1/reports/{job_id}", headers=headers(user, api_key))
    if response.status_code >= 400:
        raise RuntimeError(_error_detail(response))
    return response.json()


def _error_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return f"HTTP {response.status_code}"
    message = body.get("message") or body.get("detail") or ""
    code = body.get("code") or ""
    return f"HTTP {response.status_code} {code} {message}".strip()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    pdf: Path = args.pdf
    if not pdf.is_file():
        return _fail(f"文件不存在：{pdf}", 2)
    if pdf.suffix.lower() != ".pdf":
        return _fail("只接受 .pdf 文件", 2)

    try:
        with httpx.Client(base_url=args.base_url.rstrip("/"), timeout=60.0) as client:
            print(f"[上传] {pdf.name}", file=sys.stderr)
            job_id = upload(client, pdf, args.user, args.api_key)
            print(f"[任务] {job_id}", file=sys.stderr)
            job = wait_for_job(client, job_id, args.user, args.api_key, args.timeout)
            if job.get("status") == "failed":
                return _fail(
                    f"任务失败 {job.get('error_code')}: {job.get('error_message')}", 1
                )
            result = fetch_report(client, job_id, args.user, args.api_key)
            result["job_id"] = job_id
    except (httpx.HTTPError, RuntimeError, TimeoutError) as exc:
        return _fail(str(exc), 3)

    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
        print(f"[输出] {args.out}", file=sys.stderr)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
