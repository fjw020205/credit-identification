"""基准评测：合成样本 → 中台抽取 → 逐字段对比。

用法（在 recognition-api 的 .venv 里跑）：
  .\\.venv\\Scripts\\python.exe ..\\evaluation\\benchmark.py --base-url http://127.0.0.1:8021
关键字段不一致或状态不是 ok 时退出码为 1。
"""

import argparse
import sys
import time
import uuid

import httpx
import pymupdf

FIXTURES = [
    {
        "name": "synthetic-basic",
        "expected": {
            "name": "张三",
            "id_type": "身份证",
            "id_number": "11010519491231002X",
            "report_id": "20250101XXXX",
            "report_time": "2025-01-01",
            "credit_account_count": 2,
            "overdue_account_count": 1,
            "overdue_amount": 5000.0,
            "query_record_count": 2,
            "guarantee_count": 1,
        },
        "pages": [
            [
                "二代征信报告",
                "报告编号：20250101XXXX",
                "报告时间：2025-01-01",
                "姓名：张三",
                "证件类型：身份证",
                "证件号码：11010519491231002X",
                "信息概要",
                "信贷账户数：2",
                "逾期账户数：1",
                "逾期金额：5000.00",
                "查询记录条数：2",
                "担保笔数：1",
            ],
            [
                "信贷交易信息明细",
                "某银行 贷款 余额 1000.00 状态 正常",
                "某担保公司 担保 余额 0.00 状态 正常",
                "本页为合成评测样本，仅用于字段抽取基准",
            ],
            [
                "查询记录",
                "2025-01-01 某银行 贷款审批",
                "2025-01-02 某银行 贷后管理",
                "本页为合成评测样本，仅用于字段抽取基准",
            ],
        ],
    }
]

KEY_FIELDS = {"name", "id_number", "report_id", "report_time"}


def make_pdf(pages: list[list[str]]) -> bytes:
    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page()
        page.insert_text((60, 60), "\n".join(lines), fontname="china-s")
    data = doc.tobytes()
    doc.close()
    return data


def upload(base_url: str, user_id: str, data: bytes) -> str:
    response = httpx.post(
        f"{base_url}/v1/jobs",
        files={"file": ("benchmark.pdf", data, "application/pdf")},
        headers={"X-User-Id": user_id},
        timeout=60,
    )
    response.raise_for_status()
    return response.json()["job_id"]


def wait(base_url: str, user_id: str, job_id: str, timeout: int) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = httpx.get(
            f"{base_url}/v1/jobs/{job_id}",
            headers={"X-User-Id": user_id},
            timeout=30,
        )
        response.raise_for_status()
        body = response.json()
        if body["status"] in ("succeeded", "failed"):
            return body
        time.sleep(3)
    raise TimeoutError(f"任务 {job_id} 超过 {timeout} 秒未完成")


def fetch_report(base_url: str, user_id: str, job_id: str) -> dict:
    response = httpx.get(
        f"{base_url}/v1/reports/{job_id}",
        headers={"X-User-Id": user_id},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def values_equal(expected, actual) -> bool:
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return abs(float(expected) - float(actual)) < 0.01
    return str(expected) == str(actual)


def evaluate(fixture: dict, base_url: str, user_id: str, timeout: int) -> list[str]:
    job_id = upload(base_url, user_id, make_pdf(fixture["pages"]))
    detail = wait(base_url, user_id, job_id, timeout)
    if detail["status"] != "succeeded":
        print(f"任务失败：{detail.get('error_code')} {detail.get('error_message')}")
        return ["任务失败"]

    report = fetch_report(base_url, user_id, job_id)
    fields = report["fields"]
    failures: list[str] = []
    print(f"\n样本：{fixture['name']}  job={job_id}")
    print(f"{'字段':<24}{'期望':<24}{'实际':<24}{'状态'}")
    for key, expected in fixture["expected"].items():
        item = fields.get(key, {})
        actual = item.get("value")
        status = item.get("status")
        ok = status == "ok" and values_equal(expected, actual)
        print(f"{key:<24}{str(expected):<24}{str(actual):<24}{status}")
        if not ok:
            failures.append(f"{key}: 期望 {expected}，实际 {actual}（{status}）")
    if report.get("warnings"):
        print("警告：" + "；".join(report["warnings"]))
    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8021")
    parser.add_argument("--timeout", type=int, default=240)
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    user_id = f"eval-{uuid.uuid4().hex[:8]}"
    all_failures = 0
    key_failures = 0
    for fixture in FIXTURES:
        failures = evaluate(fixture, base_url, user_id, args.timeout)
        all_failures += len(failures)
        key_failures += sum(
            1 for failure in failures if failure.split(":", 1)[0] in KEY_FIELDS
        )

    print(f"\n合计：{len(FIXTURES)} 个样本，{all_failures} 个字段不一致，"
          f"其中关键字段 {key_failures} 个")
    if all_failures:
        return 1
    print("通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
