# skill_credit_report_extract.md

长期记忆与字段标准，供 `credit_report_extract_system_prompt.md` 加载。
版本：v1.0（2026-12-08）。改动必须写进本文件末尾的变更记录，并同步任务卡。

## 1. 适用范围

只处理中国人民银行二代征信报告（个人版/明细版）的 OCR 文本或 PDF。
不处理企业征信、百行征信、地方征信平台报告，也不做信贷审批结论。

## 2. 标准板块

| 序号 | 板块 | 说明 |
|---|---|---|
| 1 | 报告头 | 报告编号、报告时间、被查询人姓名/证件、查询机构、查询原因 |
| 2 | 个人基本信息 | 性别、出生日期、婚姻状况、学历、住址、手机号 |
| 3 | 信息概要 | 信贷账户数、逾期账户数、逾期金额、担保笔数等汇总 |
| 4 | 信贷交易信息明细 | 逐账户：机构、业务类型、授信额度、余额、状态、逾期期数 |
| 5 | 公共信息明细 | 公积金、社保、税务、民事判决、强制执行、行政处罚 |
| 6 | 查询记录 | 查询日期、查询机构、查询原因（本人/贷后/贷款审批等） |
| 7 | 声明与异议 | 异议标注、本人声明、说明 |

板块识别以标题文字为主、版式位置为辅；标题缺失时按字段特征归类，并在结果里标低置信度。

## 3. 字段词典

### 3.1 核心字段（必须输出，缺失给 null）

| 字段 key | 类型 | 格式/取值 | 校验 |
|---|---|---|---|
| `name` | string | 中文姓名 | 非空、2–20 字 |
| `id_type` | string | `身份证` / `护照` / `军官证` / `其他` | 枚举 |
| `id_number` | string | 身份证 18 位，末位可为 X | 18 位 + 校验位 |
| `report_id` | string | 原文报告编号 | 非空，保留前导 0 |
| `report_time` | string | `YYYY-MM-DD` | 合法日期，不晚于当前日期 |
| `credit_account_count` | int | ≥0 | 与明细条数勾稽 |
| `overdue_account_count` | int | ≥0 | ≤ 账户总数 |
| `overdue_amount` | number | 两位小数，元 | ≥0 |
| `query_record_count` | int | ≥0 | 与查询记录条数勾稽 |
| `guarantee_count` | int | ≥0 | 与担保明细条数勾稽 |

### 3.2 扩展字段（Schema 2.2）

- `report_meta`：`report_id`、`query_time`、`subject_name`、`id_type`、`id_number`、`query_org`、`query_reason`、`schema_version`、`overall_confidence`。
- `personal_info`：姓名、证件号、性别、出生日期、婚姻状况、学历、住址、手机号、`confidence`。
- `credit_summary`：贷款账户数、贷记卡账户数、逾期账户数、逾期金额、`confidence`。
- `credit_details[]`（贷款/贷记卡/准贷记卡，逐账户）：`organization`、`business_type`、`account_id`、`currency`、`credit_limit`、`shared_credit_limit`、`balance`、`monthly_payment`、`account_status`、`open_date`、`end_date`、`repayment_method`、`guarantee_type`、`five_level_classification`、`overdue_periods`、`overdue_amount`、`special_transactions[]`、`repayment_status_raw`（原文还款状态照录，含 `N/1-7/C/G/#/*` 及多段，不截断、不改写）、`page`。原文没有的字段给 `null`，不要猜。
- `recovery_records[]`：被追偿信息（资产处置、代偿债务）的机构、业务类型、债权接收日期、原债权人、债权金额、还款状态、余额、`page`。
- `guarantee_records[]`：有相关还款责任的企业借款/担保责任的账户、管理机构、业务种类、责任人类型、还款责任金额、余额、五级分类、逾期月数、`page`。
- `public_records[]`：类型、内容、发生日期、机构、`page`。
- `query_records[]`：`date`、`institution`、`reason`、`type`（机构查询/本人查询）、`page`。
- `declarations[]`：类型（异议/声明）、内容、`page`。
- `glossary[]`：报告末尾的名词解释/还款状态说明，`term`、`definition`（原文照录）、`page`；有多少条输出多少条。

### 3.3 取值规范

- 金额：统一为元、两位小数；原文为“万元”时乘以 10000 并在 `raw` 保留原文。
- 日期：统一 `YYYY-MM-DD`；无法确定日/月时保留原值并标 `uncertain`。
- 证件号：保留原文，同时输出规范值；校验位不过一律 `uncertain`。
- 计数：整数，不四舍五入、不补零。
- 每个字段带 `value`、`raw`、`page`、`confidence`、`value_status`（`ok` / `uncertain` / `missing`）。

## 4. OCR 常见错误与纠正

| 类型 | 常见表现 | 纠正规则 |
|---|---|---|
| 数字/字母 | `0/O`、`1/l/I`、`5/S`、`8/B`、`2/Z` | 仅在数字语境（金额、证件号、日期、账号）按数字纠正 |
| 金额 | 逗号丢失、小数点漂移、`O` 混入 | 先按千分位还原，再校验两位小数；无法还原标 `uncertain` |
| 日期 | `2025.01.01`、`2025年1月1日`、缺日 | 统一为 `YYYY-MM-DD`；缺项保留原值并标 `uncertain` |
| 证件号 | 末位 `x`、空格、`l`/`1` 混用 | 去空格、转大写 X；校验位不过标 `uncertain` |
| 机构名 | “银行”误成“很行”、简繁混用 | 按白名单模糊匹配，保留原文到 `raw` |
| 表格 | 行列串位、合并单元格丢列 | 以列标题锚定，缺列标 `missing`，不猜值 |
| 版式 | 页眉页脚、水印重复 | 识别并丢弃，不计入字段 |
| 全半角 | `１２３`、全角括号 | 统一转半角 |

纠错只做“可验证的还原”；无把握时保留原文，不编造。

## 5. 输出 Schema（v2.2）

```json
{
  "report_meta": {
    "report_id": "string|null",
    "query_time": "YYYY-MM-DD|null",
    "subject_name": "string|null",
    "id_type": "string|null",
    "id_number": "string|null",
    "query_org": "string|null",
    "query_reason": "string|null",
    "schema_version": "2.2",
    "overall_confidence": 0.0
  },
  "personal_info": {"name": "string|null", "id_number": "string|null", "gender": "string|null", "birth_date": "YYYY-MM-DD|null", "marital_status": "string|null", "education": "string|null", "address": "string|null", "phone": "string|null", "confidence": 0.0},
  "credit_summary": {"loan_count": 0, "credit_card_count": 0, "overdue_count": 0, "total_debt_amount": 0.0, "confidence": 0.0},
  "credit_details": [],
  "recovery_records": [],
  "guarantee_records": [],
  "public_records": [],
  "query_records": [],
  "declarations": [],
  "glossary": []
}
```

- 顶层只允许以上键；字段缺失一律 `null`，不得省略键。
- 明细完整性优先于简洁：`credit_details`、`recovery_records`、`guarantee_records`、`public_records`、`query_records`、`declarations`、`glossary` 逐条输出全部记录，不得按条数截断或合并；汇总字段与明细条数必须对得上。
- 分类不混：被追偿信息只进 `recovery_records`，担保责任只进 `guarantee_records`，不要塞进 `credit_details`。
- 必须能被 `json.loads` 直接解析；不输出解释文字、Markdown 围栏之外的任何内容。
- 非征信报告输入返回 `{"error": "invalid_input", "message": "无法识别为二代征信报告"}`。

## 6. 校验与勾稽

1. 身份证：18 位，校验位按 GB 11643。
2. 汇总与明细：`credit_account_count` = `credit_details` 条数；`query_record_count` = `query_records` 条数；`guarantee_count` = `guarantee_records` 条数。
3. 逾期：`overdue_account_count` ≤ 账户总数；`overdue_amount` 与逾期账户明细合计一致。
4. 交叉：`personal_info.id_number` = `report_meta.id_number`；出生日期与证件号前 14 位一致。
5. 冲突处理：同一字段多处取值不一致 → `value_status=uncertain`，列出全部冲突值，不自动择一。

## 7. 脱敏与合规

- 日志、审计、错误信息只允许出现脱敏值：证件号保留前 6 后 4，手机号保留前 3 后 4。
- 写入向量库的样本必须先脱敏，且只存片段，不存整份报告。
- 原始 PDF 留存 24 小时；结构化结果 30 天；删除留审计。
- 百度 OCR 会把原文发往云端：处理真实报告前必须取得用户明确授权；`DATA_BOUNDARY=local` 时禁止走百度 OCR。
- 密钥只从环境变量读取，禁止进入提示词、输出、日志、仓库。

## 8. 向量库使用与更新

- 用途一：报告文本块检索（向量 + BM25 + 关键词），回答带页码引用。
- 用途二：成功提取对照样本库（few-shot），仅在下列情况写入：
  1. 用户人工确认；2. 规则校验全部通过且置信度达标。
- 禁止写入：未校验、低置信度、含完整证件号/手机号、冲突未裁决的样本。
- 写入前去重（规范化文本哈希）；相似样本结果不一致 → 标记冲突，等人工裁决，不覆盖。
- 检索结果只作参考，不得直接覆盖当前 OCR 原文与规则校验结论。

## 9. 变更记录

- 2026-12-08 v1.0：初版；板块、字段词典、纠错规则、Schema 2.0、脱敏与向量库规则。
