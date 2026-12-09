"""按标注基准跑真实报告回归：上传、轮询、比对字段与明细条数。

    python evaluation/run_benchmark.py --benchmark evaluation/benchmark.template.json

基准文件里的 file 相对基准文件所在目录。
"""

import argparse
import json
import time
import urllib.request
import uuid
from pathlib import Path


def upload(base_url: str, user: str, path: Path) -> str:
    boundary = uuid.uuid4().hex
    body = bytearray()
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'.encode()
    )
    body.extend(b"Content-Type: application/pdf\r\n\r\n")
    body.extend(path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode())
    request = urllib.request.Request(
        f"{base_url}/v1/jobs",
        data=bytes(body),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "X-User-Id": user,
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())["job_id"]


def get_json(url: str, user: str) -> dict:
    request = urllib.request.Request(url, headers={"X-User-Id": user})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())


def wait(base_url: str, user: str, job_id: str, timeout: int) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        detail = get_json(f"{base_url}/v1/jobs/{job_id}", user)
        if detail["status"] in ("succeeded", "failed"):
            return detail
        time.sleep(3)
    raise TimeoutError(f"任务 {job_id} 超时")


def compare(case: dict, detail: dict, report: dict) -> list[str]:
    problems: list[str] = []
    if detail["status"] != "succeeded":
        problems.append(f"status={detail['status']}")
    if "expected_pages" in case and detail.get("page_count") != case["expected_pages"]:
        problems.append(f"pages={detail.get('page_count')}")
    if "expected_mode" in case and report.get("mode") != case["expected_mode"]:
        problems.append(f"mode={report.get('mode')}")
    for key, expected in (case.get("expected_fields") or {}).items():
        field = (report.get("fields") or {}).get(key) or {}
        value = field.get("value")
        if expected is None:
            if value not in (None, ""):
                problems.append(f"field:{key} 应为空")
        elif value != expected:
            problems.append(f"field:{key}={value!r} 期望 {expected!r}")
    for key, expected in (case.get("expected_counts") or {}).items():
        actual = len((report.get("report") or {}).get(key) or [])
        if actual != expected:
            problems.append(f"{key}={actual} 期望 {expected}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--benchmark", type=Path, required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8021")
    parser.add_argument("--user", default="benchmark")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()

    data = json.loads(args.benchmark.read_text(encoding="utf-8"))
    root = args.benchmark.parent
    failed = 0
    for case in data["reports"]:
        path = (root / case["file"]).resolve()
        if not path.is_file():
            print(f"FAIL {case['id']} 文件不存在：{path}")
            failed += 1
            continue
        job_id = upload(args.base_url, args.user, path)
        detail = wait(args.base_url, args.user, job_id, args.timeout)
        report = get_json(f"{args.base_url}/v1/reports/{job_id}", args.user)
        problems = compare(case, detail, report)
        print(f"{'PASS' if not problems else 'FAIL'} {case['id']} job={job_id}")
        for problem in problems:
            print("  -", problem)
        failed += 1 if problems else 0
        if not args.keep:
            request = urllib.request.Request(
                f"{args.base_url}/v1/reports/{job_id}",
                headers={"X-User-Id": args.user},
                method="DELETE",
            )
            urllib.request.urlopen(request, timeout=60).read()

    print("failed", failed, "total", len(data["reports"]))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
