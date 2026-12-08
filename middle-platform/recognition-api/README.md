# recognition-api

征信识别中台（第 2 轮）。已完成卡 1（配置、日志脱敏、SQLite、健康检查）、卡 2（上传、任务查询、幂等、状态机）、卡 3（PDF 逐页解析、扫描页 OCR、pages 落库）、卡 4（板块切分、提示词驱动字段抽取、校验与结果查询）、卡 5（留存清理、审计、模型 token/耗时记录）、卡 6（chunks / FAISS / BM25 混合检索、脱敏样本库）与卡 7（Deep Agent 工具、基准评测）。

## 接口

- `GET /health`
- `POST /v1/jobs`：multipart `file`，需 `X-User-Id`；配置了 `API_KEY` 时还需 `X-Api-Key`。返回 202 后在后台解析 PDF；扫描页文本少于 `OCR_MIN_CHARS` 时调用 OCR；配置了 `DEEPSEEK_API_KEY` 时继续抽取字段。
- `GET /v1/jobs/{job_id}`：仅任务归属人可查，他人一律 404。成功时 `progress=100`；失败带 `error_code` / `error_message`。
- `GET /v1/reports/{job_id}`：仅任务归属人可查；返回 10 个核心字段（`value` / `raw` / `page` / `status` / `confidence` / `alternatives`）、板块页码、Schema 2.2 报告、校验警告与 `usage`（模型、prompt/completion token、耗时）。未成功或无结果返回 404。
- `GET /v1/reports/{job_id}/blocks`：按需取原文块（`page` / `words` / `source`，已脱敏），15 页样本约 3,000 块；不含置信度，前端折叠展示，不参与业务判定。
- `POST /v1/search`：body `{job_id, query, top_k}`；仅任务归属人可查。BM25 + FAISS 混合检索，返回文本块、页码、分数与 `vector_used`；无结果返回 `message: "未找到"`。向量模型不可用时自动降级 BM25。
- `POST /v1/search/samples`：内部 Agent 用；检索脱敏且校验通过的历史样本，只作参考，不覆盖当前结果。

## 怎么跑

```powershell
cd middle-platform\recognition-api
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8021
```

配置默认值见 `.env.example`；真实配置复制成 `.env`（已 gitignore），密钥只写在那里。改 `.env` 后必须重启服务，配置在进程启动时读取。

## 上传一份 PDF

服务启动后，用脚本走完整链路（逐页解析 → 扫描页百度 OCR → DeepSeek 抽取 → 校验落库）：

```powershell
.\.venv\Scripts\python.exe scripts\upload_pdf.py 报告.pdf --out result.json

# OCR 原始 JSON → 模型分析（独立入口；先落 *_ocr.json 再出 *_report.json）
.\.venv\Scripts\python.exe scripts\ocr_json_pipeline.py 报告.pdf --out-dir ..\data\ocr_runs

# 提示词/Schema 改了以后，让已有任务按向量库重跑，不必重新上传
.\.venv\Scripts\python.exe scripts\reprocess_job.py --job-id j_xxx --docs-out ..\docs\xxx.json
```

- 默认用户 `cli-uploader`；换 `--user` 会新建任务，同用户同文件哈希命中缓存直接返回原任务。
- 输出为 `GET /v1/reports` 的完整 JSON：10 个核心字段（含页码/状态/置信度）、板块页码、校验警告、`usage`。
- 退出码：0 成功、1 任务失败、2 参数或文件错误、3 服务或网络不可用。
- 百度密钥只放 `.env` 的 `BAIDU_OCR_API_KEY` / `BAIDU_OCR_SECRET_KEY`；真实报告送百度前必须确认外发授权。

## 怎么测

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

当前 78 条：配置默认值与非法值、`/health`、SQLite 建表、证件号/手机号脱敏、上传校验、哈希幂等、并发限制、越权 404、状态机、OCR 供应商约束、电子页文本/坐标落库、扫描页走 OCR、OCR 失败落 `failed`、百度 OCR 响应解析（MockTransport）、板块切分、10 字段抽取与页码、证件号校验位、姓名冲突、汇总/明细勾稽、缺失字段、非征信输入、模型重试与鉴权失败、模型 JSON 容错、模型调用期间并发写库、usage 记录、留存清理与审计、FAISS/BM25 检索、索引损坏降级、检索脱敏、样本库脱敏与准入、SLA 超时落 `TASK_TIMEOUT`、token 预算告警、加密 PDF 拒绝。

## 数据在哪

- 数据库与上传文件：`middle-platform/data/`（`recognition.db`、`uploads/`），不入仓库。
- `pages` 存逐页文本/来源/坐标；`chunks` 存检索文本块；`reports` / `fields` 存 Schema 2.2 结果与字段证据；`usage` 存模型 token/耗时；`audit` 存上传、查询、结果查看、检索与留存删除；`extract_samples` 存脱敏且全部核心字段 `ok` 的样本。
- FAISS 索引：`middle-platform/data/index/{job_id}.faiss`（任务）与 `samples.faiss`（样本）；随任务结果删除。
- 留存：原始 PDF 24 小时、结构化结果 30 天；启动时与每次任务结束后清理，删除动作写审计，审计本身保留。
- 抽取提示词与字段标准：`middle-platform/deepagent-backend/prompts/credit_report_extract_system_prompt.md`、`skill_credit_report_extract.md`。

## 最容易坏在哪

- 配置写错（`DATA_BOUNDARY`、`VECTOR_STORE`、`OCR_PROVIDER` 只接受固定取值，模型名含 `pro` 直接拒绝）会在启动时抛错；
- `DATA_BOUNDARY=local` 却配 `OCR_PROVIDER=baidu` 会直接启动失败，避免原文外发；
- 扫描页必须配百度密钥（或安装 `rapidocr_onnxruntime` 并切 `OCR_PROVIDER=local`），否则任务以 `OCR_FAILED` 失败，不会返回空结果；
- SLA 超时以 `TASK_TIMEOUT`（504）落 `failed`：电子件 90 秒、含扫描页 180 秒，在 OCR 后、建索引后、抽取后各检查一次；后台线程无法强杀，只保证不再继续调用外部服务；
- `LLM_TOKEN_BUDGET` 默认 40000：单份报告 prompt+completion 超出只写警告并保留结果，不丢已校验字段；
- 百度 OCR 单页图片限制 10MB（base64 后），代码按 4MB 预检；超高分辨率扫描件先压缩再上传；
- `OCR_MIN_CHARS` 默认 30：电子报告封面等短文本页也会被判为扫描页而走 OCR，成本敏感时按需调小；
- 未配置 `DEEPSEEK_API_KEY` 时只解析、不抽取，`GET /v1/reports` 返回 404（本地调试用）；模型失败按 `LLM_TIMEOUT` / `LLM_AUTH_FAILED` 落 `failed`；
- `deepseek-flash` 默认开启思考，reasoning token 会吃满输出上限导致 content 为空；抽取向请求已固定 `thinking=disabled`，不要去掉；
- 模型输出过长会被截断（日志含 `finish_reason=length`）；提示词已限制数组条数和字段长度，仍失败会重试 1 次；
- 数据写入后立刻提交，再调模型；否则长事务会让状态查询报 `database is locked`；
- 留存清理只删除上传目录内的文件；数据库里的异常路径会被跳过并记警告；
- 向量模型默认 `BAAI/bge-m3`，需要 `sentence-transformers` 与权重；当前环境未安装，检索自动降级 BM25（`vector_used=false`），不影响关键词查询；
- FAISS 索引按任务独立存放，损坏或缺失时检索降级 BM25；样本库索引用 `samples.faiss`，只收全部核心字段 `ok` 且无警告的脱敏样本；
- 数据库文件被占用或目录不可写时 `/health` 返回 503；
- PyPI 直连可能长时间卡在下载；本次 `faiss-cpu` / `numpy` 用阿里云镜像安装成功，清华源未验证。
