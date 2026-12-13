# WORK.md

## 交付纪律
- 每次交付/收尾必须列出“遗漏项”和“欠债表”（含优先级、是否卡上线）；缺少任一项视为本轮未完成。

## 定级
**T2 + M**：有真实用户、写入敏感数据（征信报告）、运行期调用大模型。

## 一句话目标
用户上传二代征信报告 PDF，系统输出结构化 JSON、可视化报告页、可导出 PDF 报告与风险解读；关键字段零错误，其余字段准确率 ≥95%。

## 阶段
1. 壳：CRMEB v8.0 承载小程序端、用户、订单、次数包。**第 1 轮已收口（S1–S13）**。
2. 中台：独立识别与分析服务，负责 PDF 解析、脱敏、抽取、校验、RAG、报告生成。
3. 集成：壳通过 HTTP 调中台，壳不碰识别逻辑。

## 目录约定
- 壳：`crmeb-v8/`
- 中台：`middle-platform/`
  - `deep-agents-ui/`：Deep Agents 前端
  - `deepagent-backend/`：Deep Agent 后端（LangGraph + DeepSeek）
- 中台代码不得放进 `crmeb-v8/`；壳通过 HTTP 调中台。

## 中台当前状态
- UI：`middle-platform/deep-agents-ui`，Next.js，`http://localhost:3000`。
- 后端：`middle-platform/deepagent-backend`，LangGraph，`http://127.0.0.1:2024`，Assistant ID `credit`。
- UI 启动：`cd middle-platform\deep-agents-ui; npm run dev`
- 后端启动：`cd middle-platform\deepagent-backend; .\.venv\Scripts\langgraph.exe dev --port 2024`
- 已打补丁：`next.config.ts` 增加 `allowedDevOrigins: ["127.0.0.1"]`，解决 127.0.0.1 访问时 JS chunk 被拦截、hydration 失败。
- 依赖：前端 npm + npmmirror + `--legacy-peer-deps`；后端官方 PyPI；`colorama` 修复 Windows 日志。
- DeepSeek：`.env` 已配置，模型 ID `deepseek-flash`（不用 `deepseek-v4-pro`）；端到端已验证返回 `OK`。
- 成本观察：问答 Agent 单轮输入 **1236 prompt tokens**（压缩前 7568），系统提示 721 字符；压缩方式见第 10 轮状态。
- 密钥只放 `.env`（已 gitignore），不进仓库、不进日志。
- 识别服务（第 2 轮卡 1–7 已完成）：`middle-platform/recognition-api`，FastAPI，`http://127.0.0.1:8021`，独立 `.venv`。
  - 启动：`cd middle-platform\recognition-api; .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8021`
  - 测试：`.\.venv\Scripts\python.exe -m pytest -q`（130 条通过）。
  - 任务进度（S67）：`processing` 按阶段回报 10（开始）/30（解析完）/50（OCR 完）/60（落页）/70（索引完）/90（抽取完）/100（成功）；`jobs.set_progress` 只对 `processing` 生效。
  - 接口：`GET /health`、`POST /v1/jobs`、`GET /v1/jobs/{job_id}`、`GET /v1/reports/{job_id}`（含 `usage`）、`GET /v1/reports/{job_id}/blocks`（原文块 + `ocr_lines` 逐行置信度）、`POST /v1/search`（BM25 + FAISS，含结构化单元）、`POST /v1/search/samples`（内部样本检索）。
  - 上传校验：`.pdf` + `%PDF-` 文件头、≤20MB、≤100 页；同用户同哈希返回同一 `job_id`；已有 queued/processing 任务时返回 `429 TASK_IN_PROGRESS`；他人任务统一 404。
  - 解析（卡 3）：上传后后台逐页抽文本与坐标，文本少于 `OCR_MIN_CHARS`（默认 30）的页走百度 OCR（可切本地 RapidOCR）；结果写 `pages` 表；扫描页无密钥或 OCR 失败时任务 `failed` + `OCR_FAILED`。扫描页逐行 `text` + `confidence`（百度取 `probability.average`，本地取 RapidOCR score）另写 `ocr_lines` 表，`/v1/reports/{id}/blocks` 返回 `ocr_lines` 字段（文本同样打码，含页码/行号/坐标）。
  - 抽取（卡 4）：配置 `DEEPSEEK_API_KEY` 后，按系统提示词 + `skill_credit_report_extract.md` 切分板块并抽取 10 个核心字段；身份证校验位、金额/日期规范化、汇总/明细勾稽、冲突标 `uncertain`；结果写 `reports` / `fields`；非征信输入 `INVALID_INPUT`；模型请求固定 `thinking=disabled`。Schema 2.2：`credit_details` 扩到 19 个键（含 `repayment_status_raw` 原文状态串）、新增 `recovery_records` / `guarantee_records` / `glossary`，明细全量输出；公开样本 15/2/4/12/17 条、0 警告、850 行（S59）。token 预算默认 40000。
  - 检索与样本（卡 6）：**页级父子块**——页内按约 300 字、块间 50 字重叠切子块写 `chunks`，父块直接用 `pages.text` 整页；BGE-M3 + FAISS 建索引，BM25 混合检索；`/v1/search` 返回命中子块 `text` 与同页 `parent_text`。抽取后把 JSON 明细转成 65 条事实句（`section=结构化:*`，`app/units.py`）入同一索引，事实检索优先命中（S61）；旧任务用 `scripts/backfill_units.py` 回填。向量模型不可用时自动降级 BM25；全部字段 `ok` 且无警告的脱敏样本写入 `extract_samples`，样本也可入 `samples.faiss`。
  - 留存与计量（卡 5）：PDF 24h、结果 30 天，启动时与任务结束后清理，删除动作写审计；`usage` 记录模型 token/耗时；`GET /v1/reports` 返回 `usage`。
  - 数据目录 `middle-platform/data/`（SQLite、上传文件、`index/`，已 gitignore）；`/health` 返回服务、数据库、数据边界、向量库、存储驱动。
  - 存储（第 11 轮）：`STORAGE_DRIVER=local|minio`；`app/storage.py` 提供 `LocalStorage` 与 `MinioStorage`（S3 SDK、私有桶、24h 留存删除），`jobs.stored_path` 存 `local:`/`minio:` 引用；MinIO 未安装/未启动时 `STORAGE_DRIVER=minio` 启动即报缺失项。
  - 配置只从环境变量/`.env` 读；非法值启动即报字段名，模型名含 `pro` 直接拒绝；老库自动补 `progress`、`stored_path` 两列。
- 向量库选型：**FAISS**（`faiss-cpu`，索引文件 + SQLite 存元数据），按用户要求由 Chroma 变更；卡 6 落地。
- 向量模型（启用）：`BAAI/bge-small-zh-v1.5`（512 维，24M 参数，CPU 推理），权重在 `middle-platform/data/models/bge-small-zh-v1.5`（已 gitignore），`.env` 的 `EMBEDDING_MODEL` 指向该**本地目录**。只加载本地权重，请求期不联网下载；目录不存在时自动降级 BM25。来源：ModelScope（hf-mirror 实测约 160KB/s，ModelScope 约 1.5MB/s）。
- 旧任务（第 2 轮之前建的任务）`chunks` 没有向量、也没有 `.faiss`，检索默认走 BM25；有 `reports` 的旧任务可用 `python scripts/backfill_units.py [--job-id j_xxx]` 补结构化单元并重建整任务索引，不重跑模型。
- 日志：`httpx` / `httpcore` 日志级别固定 WARNING，避免百度 OCR 的 `access_token` 随完整 URL 落盘（P29）。
- 板块标签（v0.3.10 复核）：`sections.py` 的标题词只有“声明与异议”，表格里的“本人声明/异议标注”不再被当标题；用公开脱敏样本重跑 `split_sections` 无“声明与异议”误标，并新增回归用例 `test_table_declaration_is_not_treated_as_heading`（把两个词加回标题词表时该用例会变红，反向验证过）。
- RAG 已集成（卡 6）：页内 300 字子块写 `chunks`（父块=整页 `pages.text`）；嵌入器 + FAISS 每任务索引 + BM25 混合检索，`POST /v1/search` 返回页码、子块 `text` 与整页 `parent_text`；向量模型未安装时自动降级 BM25。
- 抽取也走向量库（S64）：索引建好后由 `rag_extract.build_context` 按块总数检索、按页去重拼上下文，再交模型出报告，`reports.summary.mode=rag`；索引不可用或上下文不足时自动回退全文抽取。开关 `RETRIEVAL_EXTRACT`（默认 true）。
- Agent（卡 7）：`deepagent-backend/agent.py` 只加载问答提示词 `prompts/agent_chat_system_prompt.md`（抽取用长提示词仍供 recognition-api 使用）；工具为 `get_job_status`、`get_report_fields`、`get_report_details`（Schema 2.2 全量明细，S60）、`list_uncertain_fields`、`search_report`、`search_validated_samples`；环境变量 `RECOGNITION_API_BASE` / `RECOGNITION_USER_ID` / `RECOGNITION_API_KEY`。Deep Agents 内置文件/子 Agent 工具通过 HarnessProfile 排除，仅保留 6 个业务工具。
- 基准评测（卡 7）：`middle-platform/evaluation/benchmark.py`（内联 1 个合成样本）与 `recognition-api/evaluation/run_benchmark.py`（按 `benchmark.json` 跑 3 份），任意字段不一致、状态不是 ok、页数/`mode`/明细条数不符时退出码 1。内联样本历史实测 10/10 字段一致。
- 提示词与长期记忆：`middle-platform/deepagent-backend/prompts/credit_report_extract_system_prompt.md`、`skill_credit_report_extract.md`（Schema 2.0、字段词典、纠错与脱敏规则）；提示词或 skill 改动需重跑同一批用例。
- OCR：默认百度 OCR（`OCR_PROVIDER=baidu`，密钥走 `BAIDU_OCR_API_KEY` / `BAIDU_OCR_SECRET_KEY`），可切本地 RapidOCR；`DATA_BOUNDARY=local` 时配置强制禁止百度。**真实报告送百度前必须取得用户明确授权，未确认前只用合成/脱敏样本。** 已用合成纯图片 PDF 实跑验证（S45）：3 页 `source=ocr`、9/10 字段 `ok`、usage 4206/655 token；密钥只在 `recognition-api/.env`。
- 上传入口（单份 PDF）：`cd middle-platform\recognition-api; .\.venv\Scripts\python.exe scripts\upload_pdf.py 报告.pdf --out result.json`，输出为完整结果 JSON，退出码 0 成功 / 1 任务失败 / 2 参数错误 / 3 服务不可用。
- OCR JSON 入口（S62）：`python scripts\ocr_json_pipeline.py 报告.pdf --out-dir ..\data\ocr_runs`，百度 OCR 逐页原始 JSON（words/probability/location）落 `*_ocr.json`，再以逐行 JSON（page/min_conf/lines）交 DeepSeek 出 `*_report.json`；独立于主 pipeline，密钥只读 `.env`。
- 限额：SLA 电子件 90 秒、含扫描页 180 秒，超时落 `TASK_TIMEOUT`（504）；单份模型 token 预算 20000，超出只写警告、保留结果。
- 壳健康检查：`http://127.0.0.1:8011/health.php` 返回 `{status, database, redis}`，异常 503；只报可用性，不返回连接信息。
- Agent UI 联调（S51/S60）：`localhost:3000` + `127.0.0.1:2024` + assistant `credit` 问答通过；`langgraph dev` 会通过 WatchFiles 监听 `agent.py` 自动重载，但改工具或提示词后仍以重启 2024 并重跑一条问答为准确认。本地测试要设 `RECOGNITION_USER_ID` 与任务归属一致（S60 设为 `public-sample-6`）。
- UI 补丁：`deep-agents-ui/src/app/layout.tsx` 的 `<html>` 加 `translate="no"` 与 `notranslate` meta，防止 Edge/Chrome 自动翻译改写 DOM 导致 hydration 报错（P27）；该目录是独立 git 仓库，补丁为本地改动。

## 环境事实（实测）
- 系统：Windows，PowerShell 5。
- 壳源码：`crmeb-v8/`（CRMEB v8.0，默认分支，工作区干净）。
- 壳技术栈：PHP 8.2–8.4（默认 8.4）+ ThinkPHP 8；管理端 Vue 3 + Vite；移动端 uni-app。
- PHP：`tools/php84/php.exe`，**8.4.28 NTS**；统一用 `tools/php.cmd` 调用（会设置 PHPRC，否则 php.ini 不生效）。
- PHP 扩展：已启用 curl、fileinfo、gd、mbstring、mysqli、openssl、pdo_mysql、zip、redis；bcmath 与 SimpleXML 内置。
- Composer：`tools/composer.phar`，2.11.3；后端 `vendor/` 已完成安装。
- MySQL：本机 **8.0.30** 已在 3306 运行（`MySQL80` 服务，自动启动）。业务库 `crmeb`，专用账号 `crmeb`，密码只写在 `backend/.env`；全局 `sql_mode=NO_ENGINE_SUBSTITUTION`（已 `SET PERSIST`，否则建表报 `Invalid default value for 'add_time'`）。
- Redis：WSL2 Ubuntu-22.04 内 **6.0.16**，配置文件 `/etc/redis/credit.conf`，绑定 `127.0.0.1:6379`，`protected-mode yes`；密码在 `backend/.env` 的 `REDIS_PASSWORD`（已从 123456 换成 32 位随机密码，不写进文档）。
  - 启动：`wsl.exe -d Ubuntu-22.04 -u root -- bash -lc "redis-server /etc/redis/credit.conf"`（前台运行，需保持进程）。
  - 复核：Windows 侧 127.0.0.1:6379 可连；LAN `192.168.1.13:6379` 与 WSL IP `172.17.7.65:6379` 均不可达；无 portproxy/防火墙放行。
  - 旧密码已弃用；壳的 PHP 用 `.env` 新密码 `PING` 成功，不带密码返回 `NOAUTH`。
  - Memurai 的 MSI 在本机报 2502/2503 与自定义动作错误 5，安装失败；7-Zip 下载也被网络阻断，故用 WSL 兜底。
- Node：v22.23.4；npm 10.9.9；pnpm 12.16.1。
- Docker：未安装，不使用。
- 安装结果：CRMEB 安装向导已完成，144 张表、1 个管理员、22 个插件；`backend/public/install.lock` 已生成。本地默认管理员 `admin / crmeb.com`，上线前必须改。

## 当前状态

- 第 1 轮壳已跑通：后端 8011、管理端 1619、H5 8080 同时在线；全量重启后三端仍返回 200。
- 收尾复跑：8011/1619/8080/3000 均 200；中台 2024 `/ok` 正常；Redis PONG。
- 第一轮已关轮：遗漏项已于 逐条核对归档（见 `spec.md`）；根仓库同日建仓并打 tag `v0.2.0`。
- 版本库：根目录 `Credit Identification` 是 git 仓库，首个提交 `6df735d`，当前 tag `v0.3.11`（第 12 轮收尾）；远程为 `github.com/fjw020205/credit-identification`（main 与全部 tag 已推送）。`.gitignore` 忽略 `crmeb-v8/`、`middle-platform/deep-agents-ui/`（各自带独立 git）、`middle-platform/data/`、`**/.venv`、`**/node_modules`、`**/.env` 与 `tools/` 下二进制压缩包。
- 管理端登录成功，进入 `/admin/index`；H5 首页跳转 `/pages/index/index`，主要接口无 500。
- 登录页窄屏修复：断点 768→1200；814px 下 swiper 隐藏、卡片居中、无横向溢出、logo 正常；宽屏仍保留 swiper。
- 管理端 30 秒超时已修复：`eb_ai_mcp_server` 内置记录 `tools` 缓存为空，`/adminapi/aiagent/options` 触发 Web 内自调用同一单线程 PHP 服务形成回环；已用独立 CLI 进程同步 57 个内置工具，options HTTP 200 / 1.01 秒（CLI 直调 61ms）。
- H5 首屏已提速：后端换成 nginx + 4 个 php-cgi 并启用 opcache；H5 FCP 2.6 秒、商品区 3.7 秒；样式完整，无丢失。
- S1–S8 全部通过；S5 修复后复验：Redis 停止时 API 503 + 页面“缓存服务不可用，请稍后重试”+“重新连接”，恢复后首页正常。
- 文档已补：`README.md`、`problem.md`、`验证记录.md`、业务/产品/技术/接口四段、遗漏项清单、收尾与欠债表。
- 中台骨架已启动：UI 3000、LangGraph 2024、assistant `credit`；DeepSeek `deepseek-flash` 端到端通过。
- 数据边界（已确认并落地）：真实报告先本地脱敏（`tools/mask_credit_report.py`，`leaked_values 0`、`leftover_name_lines 0`）再进链路，原报告不送百度 OCR；报告原文只在本机留存并按页对照，不进仓库、不进日志。

## 欠债表（未解决）

| # | 项 | 优先级 | 卡上线 | 计划/状态 |
|---|---|---|---|---|
| 20 | 备案 HTTPS 域名与合法域名 | P2 | 是 | appid 已写入 `wx268d24026b15198d`；request/uploadFile/downloadFile 三类合法域名与备案域名仍缺，真机只能走“开发调试”跳过校验 |
| 21 | 小程序真机预览依赖手动扫码 | P3 | 否 | 任何小程序改动仍需人工扫码；第 12 轮已真机确认隐私授权由微信官方弹窗接管，code-level 部分全部验证完 |
| 49 | `search_job` 对全部候选取回后统一打码 | P3 | 否 | P2 去重把 `[:top_k]` 移到收敛之后，`results` 推导式会对全部 `combined>0` 候选各调两次 `mask_text`；语义等价，但报告页数多时是白做开销。下次重构改为"先在候选索引上按父块键收敛，再只对 top_k 条构造结果"，打码次数从 N 降到 5 |

已完成项按轮次保留在各轮状态里，不在欠债表重复。

**关于 #21 的说明（它不是没干完的活）**：小程序这类项目，任何改动要看到真机效果，都得由人拿手机扫一次预览码，没有工具能替你点。所以它记在这里的意思是“每次回归都要预留一次人工扫码”，而不是“这里缺一块功能”。该验的部分已经在第 12 轮一次性验完：免登录被拦、隐私授权由微信接管、指引入口能打开、上传→识别→导出整条链路跑通（S160–S165）。换句话说，它影响的是效率，不影响能不能交付。

## 优化表（演示级已完成，可选增强）

| # | 项 | 优先级 | 说明 |
|---|---|---|---|
| 24 | 真实微信支付/阿里云短信账号 | P3 | mock 已覆盖验签、幂等、状态机、频控与退款，演示项目视为完成；接真实账号需企业资质 |
| 25 | 真实 MinIO 服务联调 | P3 | 适配层与 Fake 客户端已测通；有 Docker 或 minio.exe 时切 `STORAGE_DRIVER=minio` 复测 |
| 7 | 本地 RapidOCR 实测 | P3 | 代码已实现（`OCR_PROVIDER=local`，见 `app/ocr.py`），缺安装 `rapidocr_onnxruntime` 与实跑验证；当前默认百度 OCR |
| 39 | 基准接入 CI | P3 | 仓库目前没有 CI（无 `.github/workflows`），基准靠本地 `run_benchmark.py` 手动跑 3/3；`masked-real.pdf` 按 `.gitignore` 只留本地 |
| 40 | 上线检查清单（汇总，与 #20 重叠） | P2 | 备案 HTTPS 域名 + request/uploadFile/downloadFile 合法域名（#20）；~~隐私指引审核通过、上传页接入弹窗~~ 第 12 轮已完成；导出与留存口径已在第 12 轮复核。执行时以欠债 #20 为准 |
| 43 | 本地 mkcert HTTPS 演示 | P3 | 未做：`tools/nginx` 无 443 配置、无证书；只对 H5 有意义，小程序不认自签证书，仍走开发者工具调试模式 |
| 44 | RAG 精选与 Rerank | P2 | 检索目前只当内容门禁：`rag_extract.build_context` 以 `total_chunks` 当 top_k，`extract_from_vector` 实际用 `list_pages` 全量页，**排序不影响送入模型的内容**。实施方案见下方说明，待定范围 |
| 45 | 真实报告送百度 OCR 的授权 | P2 | 现在只跑脱敏样本；真实报告送百度需本人书面授权，未授权前坚持“原报告不出本机”（`problem.md` P31） |
| 46 | OCR 低置信度行纠错 | P3 | **已关闭（v0.3.13）**：低置信度行（<90%）进人工复核清单，数字串里的易混字母（O→0、l/I→1、S→5、B→8 等）给出建议修正值；`GET /v1/reports/{id}/blocks` 返回 `needs_review`/`suggested_text`/`review_reason`/`review_count`，结果页逐行显示“待复核/建议值”，一份报告汇总一条识别提示。**不做**二次 OCR 识别（会额外消耗百度配额，`#45` 未授权前不动） |
| 47 | 运维告警接真实渠道 | P3 | `ops-check.ps1` 支持 `OPS_ALERT_WEBHOOK` 但从未配置验证；当前告警只落 `middle-platform/data/ops/alerts.log` |

> 上表 #44–#48 是 v0.3.11 收尾自查（S166–S170）补记的：之前只写在某一轮的正文里，没进表，等于没登记。**其中 #48 已关闭**（v0.3.12，反向验证 5 组，见 `验证记录.md` S171；顺带修掉验收脚本的 IP 日限污染，`problem.md` P85）；**#46 已关闭**（v0.3.13，低置信度行复核 + 数字串规则纠错，见 `验证记录.md` S172–S179）。

**#44 RAG 实施步骤（待定范围，按依赖排序）**

1. **S1 检索评测集**：20–30 条真实问法 + 预期页码，新增 `scripts/eval_retrieval.py`，输出 Recall@5 / MRR / 命中页数。没有它，任何“优化”都无法判断变好还是变坏。
2. **S2 让检索真正参与筛选**：`build_context` 的 top_k 从 `total_chunks` 改为按板块查询分召 top-N（N≈8），信贷明细/查询记录这类表格板块保留整页兜底；抽取改用召回页集合；留开关 `RAG_CONTEXT_MODE=gate|select` 可一键回退。
3. **S3 Rerank**：本地 `bge-reranker-base` 对召回 top-30 重排；模型缺失时降级为 RRF 融合（BM25 + 向量排名倒数融合），不引入硬依赖。
4. **S4 分块与清洗**：页眉页脚剔除（多页重复短行）、按空行/表格行/板块标题边界切块；嵌入模型是否从 `bge-small-zh-v1.5` 换 `bge-m3`（2GB+、CPU 慢 3–5 倍，需重建全部索引）由你定，默认不换。

推荐顺序 S1 → S2 →（看数据）S3；S4 只先做“页眉页脚剔除”。

## 第 13 轮状态（RAG 评测驱动的表述与检索修正）— 进行中，未提交
- 背景：外部 RAGAS 评测（独立仓库 `RAGAS-Credit_Identification`）发现 `answer_relevancy` 偏低，且同页多个子块会把 `top_k` 名额吃满。
- 已改（3 个文件，均未提交）：`agent_chat_system_prompt.md`（正文禁出现 `status/confidence/warnings` 等内部字段名；保留“字段有矛盾/缺失时说一句并给页码”；非明细 15 行、明细不受限并按六段分组；`search_report` 用“机构+时间+字段”复合 query）；`app/search.py`（先按整页原文收敛再取 `top_k`，键为空时退回片段）；`tests/test_search.py`（新增同页去重回归用例）。
- 验证：中台 130 passed；去重前后实测覆盖页数 1→2、父块 1→5（S180/S181）。
- 评测数据（S182）：23 题 × 2 遍，faithfulness 0.9066/0.9087、answer_relevancy 0.8242/0.7895、context_precision 0.6951/0.7156、context_recall 1.0/1.0、grounded 0.9412/0.9375；五项极差 <0.04，但 9 题单题波动 >0.1。
- 结论口径：改动来源与分数有关，但**实测没有分数收益**（有表格旧版 ar 0.7568 vs 无表格新版 0.7493），不宣称“优化有效”；`results` 对全量候选打码的性能开销记欠债 #49。
- 未提交原因：等评测侧完成 `#0` 三遍复跑与改前/改后对照，再决定提交与打 tag。

## 第 12 轮状态（T2 合规、隐私授权与完整导出）— 已关轮

规格：`docs/第12轮规格.md`（v0.3.9；收尾补丁 v0.3.10 / v0.3.11，见下）。

- 表结构版本化：`install_tables.php` 新增版本表 `eb_credit_recognition_schema`，版本 001（6 张表 + 种子）/002（job 复核四列）；支持 `--status` 与 `--rollback=NNN`（不带 `--yes` 只打印）。实跑：应用 001+002 成功，二次运行“无待应用迁移（幂等）”，002 回滚干跑正常。
- 权限矩阵：`docs/权限矩阵.md` 覆盖 19 个接口；新增 `scripts/verify_admin_permission.php`，自建无权限角色与临时账号直调三个管理端接口，**实测结果是 `status:400 / 暂无权限`（不是 403，`AuthException` 无 code 时全局按 400 返回）**，5/5 通过并自动清理临时数据。
- 隐私授权：`manifest.json` 的 `__usePrivacyCheck__` 为 `true`。**最终采用微信官方隐私弹窗**（未授权账号进登录页时由微信弹出，同意后才允许选文件）；上传页保留「查看《用户隐私保护指引》」入口（`wx.openPrivacyContract`）与开发环境授权状态自检。自绘弹窗（`wx.onNeedPrivacyAuthorization` + `open-type="agreePrivacyAuthorization"`）在真机实测无生效机会，已删除，原因见 `problem.md` P84。
- 导出 PDF：`export_pdf` 由 1 页摘要改为完整版——核心字段（页码 + 状态）、需复核项、风险解读、识别提示、10 个明细板块（逐条带页码）、免责声明、每页页脚“第 X / Y 页”；**写文字出口统一走 `mask_text`**（新增 16–19 位卡号规则），不含报告原文与 OCR 逐行。
- 测试：recognition-api 120 passed（新增 7 条导出用例 + 1 条卡号打码）；deepagent-backend 8 passed；`verify_billing.php` 14/14；`verify_admin_permission.php` 5/5；`run_benchmark.py` 3/3 PASS。
- 真实服务点验：重启 8021 后导出合成样本，2 页、含“报告明细”“第 4 页”“第 13 页”与页脚，证件号显示为 `110105********002X`。
- 未验证：无（小程序侧仅剩“任何改动都需人工扫码”这一固有成本，见欠债 #21）。
- 操作注意：**改完 recognition-api 代码必须重启 8021**，否则导出仍是旧格式（本轮踩过，见 `problem.md` P77）。

### 第 12 轮收尾补丁（v0.3.10）

- 导出页脚加**导出流水号 + 导出时间**（流水号即 `audit` 自增 id，可回查谁在何时导出），并把“不含原文与 OCR 逐行”的说明移到正文末尾；`add_audit` 改为返回流水号。
- 板块标签复核：公开脱敏样本无“本人声明/异议标注”误标，补回归用例并做反向验证（把两个词加回标题词表 → 用例变红）。
- H5 浏览器实测：登录 → 上传页载入示例报告 → 导出 PDF（200、无报错）→ 次数包获取验证码（演示固定 123456）→ 下单 → 模拟支付 → 退款；状态 待支付/支付中 → 已支付 → 已退款，次数 1 → 6 → 1（买的是 5 次套餐）。
- 修 H5 开发辅助：示例报告改走同源 `/static/credit_sample.pdf`（后端静态资源不带 CORS 头，跨源下载会被浏览器拦），小程序端仍用 `HTTP_REQUEST_URL`；`.env.development` 入库值改回 `http://localhost:8011`，真机联调临时改局域网 IP、不提交。
- 工作区噪音清理：`backend/public/assets`、`vendor`、`public/index.html`、admin `package-lock.json` 恢复为已提交版本，构建产物孤儿文件清掉；两个测试文件的纯换行差异也恢复。
- 仍未验证：真机隐私弹窗点击（需人工扫码，欠债 #21）。
- 演示数据变更：H5 联调期间把 uid=1 的次数余额重置为 1（原值未知），密码测试后已还原原哈希。

### 第 12 轮收尾补丁（v0.3.11，小程序真机链路收口）

- **appid 修正**（`problem.md` P83）：`src/manifest.json` 的 `mp-weixin.appid` 由 `wx981b086f407a0b19` 改为公众平台真实值 `wx268d24026b15198d`，重新编译并核对 `dist/dev/mp-weixin/project.config.json` 一致；README/WORK 记录同步。换号扫码报「暂无体验权限」的根因即三处 appid 各不相同（源码 / 产物 / 后台）。
- **隐私授权定案**（`problem.md` P84）：真机确认未授权账号进登录页时由**微信官方弹窗**接管；自绘弹窗因监听注册在上传页 `onLoad`、登录页先触发授权而永远轮不到，已删除（-90 行）并改为页面内「查看《用户隐私保护指引》」入口。产物核对：wxml 无 `agreePrivacyAuthorization`、js 无 `onNeedPrivacyAuthorization`、含 `openPrivacyContract`。
- 真机验证：微信官方隐私弹窗接管授权（S162）、上传页「查看《用户隐私保护指引》」可打开微信官方指引页（S164）、主链路“上传 → 识别 → 导出”复跑通过（S165：2 页 PDF，明细带页码、证件号打码、页脚含导出流水）。
- 仍未验证：无 code-level 遗留。

### 第 12 轮收尾补丁（v0.3.13，截断告警与低置信度复核）

- **截断/漏页不再静默**：抽取时每页是否进了模型上下文现在都有账——`report_meta.pages_truncated`（被截断的页）、`report_meta.missing_pages`（整页没进任何一批提示词），并生成两条用户可读的识别提示（“第 N 页文本超长被截断…”“第 N 页未进入抽取上下文…”）。`GET /v1/reports/{id}` 顶层同时返回 `pages_truncated` / `missing_pages`，结果页“识别提示”与导出 PDF 的“识别提示”节共用同一份 warnings。
- **顺手补掉一类真丢页（`problem.md` P86）**：分批抽取时术语/说明页以前只用 `pages[-2:]` 兜底，夹在中间的说明页永远送不进模型。现在先按板块 `术语与说明` 送抽取，没有该标题才退回最后两页兜底。
- **#46 关闭（低置信度行复核）**：`LOW_CONFIDENCE_THRESHOLD=0.9`（与结果页标红阈值一致）。低置信度行进复核清单；其中“数字串里混入易混字母”的行给出建议修正值（O→0、l/I→1、S→5、B→8、Z→2、G→6、q→9；字母占比 >40% 或整串无数字则不猜），正文/机构名一律不动，**建议值不覆盖原文**。`/v1/reports/{id}/blocks` 新增 `needs_review`、`suggested_text`（同样打码）、`review_reason`、`review_count`；结果页 OCR 逐行显示“待复核：建议改为「…」（置信度 71% …）”，卡片标题带“N 行待复核”。
- 测试：recognition-api **129 passed**（新增 9 条）；反向验证 5 条用例全红（S179a/S179b）。
- **遗漏项（逐条给结论）**：①低置信度行**二次 OCR 重识别**——不做，要额外消耗百度配额，且 #45 未授权前不送真实报告；②人工复核结果**回写数据库**——不做，结果页保持只读，改动需编辑入口 + 权限 + 审计，另开一轮；③结果页新提示的**视觉确认**——待联调（当时 8021/8011 都连不上）；④H5/真机回归——同上，且小程序任何改动仍需人工扫码（欠债 #21）。
- **欠债表**：本轮无新增欠债；既有 #20（备案域名，卡上线）、#21（真机人工扫码，固有成本）不变。

- 未验证：结果页新提示的视觉展示（本机 8021/8011 当时都连不上，无真实任务可开；模板用 `@vue/compiler-sfc` 编译 0 错误、`dev:mp-weixin` 差量编译 `DONE`），列为待联调确认。


## 第 11 轮状态（外部依赖适配层）

规格：`docs/第11轮规格.md`（v0.3.8）。

- 壳侧新增 `provider/`：`PaymentProvider`、`SmsProvider`、`Factory`；mock 与真实实现各一套，`.env` 的 `PAY_DRIVER` / `SMS_DRIVER` 一行切换。
- 支付：次数包、订单、回调流水、短信审计四张表；状态机 `pending → paying → paid → refunded`；HMAC-SHA256 验签、±300 秒时间窗、nonce 防重放、`notify_id` 唯一键 + 行锁 + 事务；支付成功与次数入账同事务，退款只在次数未使用时允许。
- 短信：60 秒/号、10 条/日/号、30 条/日/IP、5 分钟有效、错 5 次锁 15 分钟、一次性 ticket；mock 固定 123456。
- H5：`packages.vue`、`pay.vue`；次数为 0 时引导购买；H5 构建通过（4 页）。
- 中台：`app/storage.py` local/MinIO 双实现；上传、流水线、留存、删除、`/health` 全接；recognition-api 110 passed（新增 5 条存储测试）。
- 解耦检验：`backend/app`、`backend/crmeb`、`backend/driver`、`backend/config` 对模块零引用；模块 PHP lint 全过；未登录访问新接口 401，回调坏签名 HTTP 401。
- 验收脚本：`crmeb-v8/backend/modules/credit_recognition/scripts/verify_billing.php`，14 项全过。
- 真实边界：无商户号/短信账号，微信支付与阿里云短信只做配置校验 + 离线签名测试；MinIO 用 Fake 客户端测通，未起真实 MinIO 服务。
- 收尾复跑：recognition-api `pytest -q` 110 passed；deepagent-backend `pytest tests -q` 8 passed；模块 35 个 PHP 文件 lint 0 失败；核心目录（`backend/app`、`backend/crmeb`、`backend/driver`、`backend/config`）diff 为 0；`verify_billing.php` 14 项全过；`run_benchmark.py` 3/3 PASS（含 1 份本地脱敏真实样本）；H5 构建产物 4 页（index/result/packages/pay）。
- H5 浏览器点击全流程：用 mock 短信 `123456`、mock 支付从登录点到退款，余额 1→2→1，订单状态 已支付→已退款，无残留扣次。
- 小程序：`ocr_lines` 结果页逐行展示（按页翻页、置信度低于 90% 标红）；“我的”页新增“征信识别”入口；`manifest.json` 写入正式 appid `wx268d24026b15198d`，构建产物 `dist/dev/mp-weixin` 不再是 `touristappid`。
- 真机验证：预览扫码后，手机上传 `masked-real.pdf` 识别成功，字段、明细、查询记录、原文按页、OCR 逐行均正常。
- 小程序选文件：隐私指引未生效时真机报 `api scope is not declared`；演示构建临时把 `__usePrivacyCheck__` 设为 `false` 绕过，第 12 轮已定案：改用微信官方弹窗 + 页面指引入口（见第 12 轮状态）。
- 本地启动：`tools/start-backend.bat` 修复 NGINX 环境变量冲突与中文注释问题，一次拉起 8011 + 8021；后台无窗口启动方式见 `tools/run-services-hidden.ps1`。
- 导出 PDF：第 11 轮只导 1 页摘要（核心字段 + 风险解读 + 免责声明），**第 12 轮已改为完整导出**。


## 第 10 轮状态（质量线）

规格：`docs/第10轮规格.md`（v0.3.6）。

- #4 提示词瘦身：问答 Agent 改用 721 字符专用提示词（约束/页码/打码/工具规则保留），并用 `HarnessProfile` 排除内置 `ls/read_file/write_file/edit_file/glob/grep/execute/task` 与默认通用子 Agent。单轮输入 7568 → **1236** tokens；真实问答回归（任务 `j_9d95c531059345e2`）调 `get_job_status` + `get_report_fields`，答案含页码、PII 打码、uncertain 提示。
- #9 OCR 行置信度：新增 `ocr_lines` 表（页码/行号/文本/置信度/坐标），百度 `probability.average` 与本地 RapidOCR `score` 均落库；`GET /v1/reports/{id}/blocks` 新增 `ocr_line_count`、`ocr_lines` 字段，文本照样打码；旧 provider 无逐行能力时自动降级，不影响任务状态。
- 测试：recognition-api 105 passed（新增 3 条），deepagent-backend 8 passed（新增 2 条提示词/工具守卫）。

## 第 9 轮状态（已完成验证）

规格：`docs/第09轮规格.md`（v0.3.2，A 线补丁见 v0.3.4/v0.3.5）。

- 真实个人报告（3 页文字版）只在本地脱敏后处理，未送百度 OCR；抽取仅调用 DeepSeek。
- 脱敏工具 `tools/mask_credit_report.py`：5 处黑框，原值残留 0、姓名行残留 0、元数据清空。
- 首版漏打码“姓名：XXX”行，已删除涉事任务并修复；修正后 `name`、`id_number`、`report_id` 均为 missing。
- 真实抽取结果：明细 4（第 1 页信息概要）、查询 4（第 2 页），其余为空；无证件号/手机号残留。
- 发现两处真实版式问题（#24）：第 2 页“机构查询记录明细”未识别；第 3 页“说 明”并入查询记录。已修规则并复测：第 3 页归入“术语与说明”，抽取仍为 4 条明细、4 条查询，字段状态不变。
- 脱敏扫描件（纯图片 PDF）已送百度 OCR：改用高精度含位置版（accurate）后，3 页全部 OCR，识别 1,687 字；按坐标把表格行合并（第 2 页 15 行、15 处分隔），抽取结果 4 条明细、4 条查询，字段状态与文字版一致；无证件号/手机号残留。OCR 表格重建（#25）已完成。
- 真实报告任务跑完即删，uploads/index 清零；报告原文不写入仓库。
- 上线前六项收口：备份/恢复演练、权限脚本幂等、无 chunks 旧任务清理、基准模板与评测、H5/管理端真实报告复测、监控/告警/日志轮转，全部完成（v0.3.4，记录 S118–S123）。
- 备份：`scripts/backup_db.py`（默认保留 7 份）+ 计划任务 `CreditRecognitionBackup` 每日 03:00；恢复校验 `--restore-check-only`。
- 监控：`tools/ops-check.ps1` 每小时（登录后 2 分钟再跑一次）检查 8021/8011/8080/1619/Redis/备份任务；失败写 `middle-platform\data\ops\alerts.log`，可选 `OPS_ALERT_WEBHOOK`。
- 日志：中台 `middle-platform\data\logs\recognition.log`（5MB × 5 进程内轮转）；壳日志由 `tools/rotate-logs.ps1` 每日 03:30 压缩归档（7 天转存，30 天清理）。
- 复测：H5 明细 4/查询 4、姓名与证件号显示 `—`；管理端复核详情信贷账户 4/查询记录 4；任务已删、uid1 余额 0。
- A 线补丁（v0.3.5）：删除旧测试任务 `j_fca9b609107d422b`（中台 + 壳表）；`tools/ops-check.ps1` 告警按地址自动适配飞书/企微/通用并做反向验证；管理端复核详情新增“信贷明细/查询记录”两张表（15/12 条浏览器复测通过）；基准集扩到 3 份（脱敏真实 + 2 份合成，3/3 PASS）；`benchmark.json` 与 2 个合成 PDF 在 `recognition-api/evaluation/` 入库，脱敏真实样本只留本地。
- 基准样本目录用 `evaluation/fixtures/`（`data/` 会被 recognition-api 的 `.gitignore` 忽略）；合成样本 `source=synthetic`，3 页小样本按设计回退 `mode=llm`。

## 第 8 轮状态（已完成）

- 板块按页落块：`split_sections` 每页 flush，页码不再错位；单页超限再按行切，覆盖 50+ 账户场景。
- 担保/追偿去重按核心业务键，容忍 `open_date` 缺失与别名（`claim_receipt_date` 等）。
- 新增 `scripts/backfill_index.py`：回填 7 个旧任务的 FAISS 索引；6 个无切块任务跳过。
- `/health.php` 503 分支验证通过（临时改错 Redis 端口 → 503 degraded → 恢复 200）。
- Redis 登录启动项：`tools/start-redis.ps1` + 启动文件夹 `credit-identification-redis.cmd`（无管理员权限）。
- 普通管理员：角色「征信复核员」（菜单 6951–6954）+ 账号 `reviewer`；复核列表/详情/保存均验证通过，非复核菜单不可见。
- 全链路：壳上传→扣次数→完成→报告 15/2/4/10/12/4/18，原文块 3038；测试任务已删除。
- 验收：`pytest -q` 97 passed；规格见 `docs/第08轮规格.md`。
- 仍未处理（其中支付/短信/对象存储、appid/真机、提示压缩已在第 10–11 轮处理）：真实 OCR 授权、RAG 精选与 Rerank、RapidOCR。

## 第 7 轮状态（已完成）

- completion 分批：头部、信贷明细、担保/追偿、公共/查询、声明、术语共 6 批；单批最大 5,463 tokens，均 < 8,192。
- 合并去重按业务键与字段别名处理，真实任务结果 15 / 2 / 4 / 10 / 12 / 4 / 18，`warnings=[]`。
- 声明按全页关键词扫描，页码修正为 2/6/9/13；板块标题支持中文序号，去掉“本人声明/异议标注”误判。
- 验收：`pytest -q` 95 passed；`reprocess_job.py` 落库与向量单元重建成功；记录见 S98–S102。
- 全链路复测：新 PDF 上传（6 批、usage 50,399/9,008）、壳接口、H5 真实登录均通过，结果 15/2/4/10/12/4/18；文字版样本 OCR 页=0。
- 规格：`docs/第07轮规格.md`。

## 第 6 轮状态（已完成）

规格：`docs/第06轮规格.md`。

- 结果页接通中台完整 `report`：报告信息、个人信息、信贷汇总、信贷明细（15×19）、追偿、担保、公共记录、查询、声明、术语表。
- 新增 `GET /api/v2/credit/blocks/{job_id}`，结果页“原文按页”共 15 页，可翻页。
- 微信小程序 `build:mp-weixin` 通过，自动注入 `pages-modules/credit_recognition` 分包；导出改为 `uni.downloadFile + uni.openDocument`。
- 验收：S93–S97 通过；未配 appid/合法域名，未真机验证。
- completion 分批留第 7 轮。

## 第 5 轮状态（已完成）

- 打包范围：聊天 PII 打码、管理端复核台、H5 导出真实点验；规格见 `docs/第05轮规格.md`。
- Agent：新增 `deepagent-backend/pii.py`，工具输出统一打码证件号、手机号、16–19 位卡号；6 条单测通过，实测工具输出不含完整证件号。
- 复核台：后台新增“征信复核”菜单（id=6951）与列表/详情/复核接口；表新增 `review_status/review_note/reviewed_by/reviewed_at`。
- H5：浏览器点击“导出 PDF”后真实下载 `credit-j_fca...pdf`，5,934 字节、`%PDF-`。
- 验收：S86–S92 全部通过。

## 第 4 轮状态（已完成）

- 打包范围：P0-1 删除、P0-2 失败重试、P1-6 导出/风险解读；规格见 `docs/第04轮规格.md`。
- 中台：新增 `DELETE /v1/reports/{job_id}`、`GET /v1/reports/{job_id}/export.pdf`，报告响应加 `risk`；同哈希 `failed` 任务重传时清空旧产物、重置 `queued` 并重跑。
- 壳侧：新增 `DELETE /api/v2/credit/report/{job_id}`、`GET /api/v2/credit/export/{job_id}`；结果页加风险解读、导出、删除；失败后“重新识别”复用已选文件。
- 风险解读口径：规则生成，不调用模型；固定带“仅供参考，不构成信贷建议”。
- 验收：S78–S85 全部通过；中台 `pytest -q` 84 passed；实测任务 `j_fca9b609107d422b`（导出 5,933 字节）、`j_fda6de2c785a4720`（重试后仍失败并退次，随后删除）。
- 已知限制：H5 导出按钮未做真实点击下载验证；公开样本 PDF 在停旧进程后丢失，索引已回填。

## 第 3 轮状态

规格：`docs/第03轮规格草案.md`。

- 壳侧新增独立模块 `crmeb-v8/backend/modules/credit_recognition/`（Controller / Service / Client / DAO / Model），只通过 HTTP 调中台；`backend/app/`、`backend/crmeb/`、`backend/driver/` 零改动。
- 接口：`POST /api/v2/credit/upload`、`GET /api/v2/credit/job/{job_id}`、`GET /api/v2/credit/report/{job_id}`、`GET /api/v2/credit/quota`，均需登录。
- H5：`src/pages-modules/credit_recognition/`（上传页 + 结果页），分包自动注册，不改 `src/pages.json`。
- 配置：`backend/.env` 的 `[RECOGNITION] BASE_URL / API_KEY / USER_PREFIX`；新用户送 1 次，上传成功扣 1，任务失败自动退回，同文件哈希不重复扣。
- 建表：`tools\php.cmd crmeb-v8\backend\modules\credit_recognition\scripts\install_tables.php`。
- 验证：S68–S77 全部通过；实测任务 `j_fca9b609107d422b`（成功）、`j_fda6de2c785a4720`（失败退次）。
- 操作注意：已在运行的 H5 dev server 需重启一次才能识别新增分包；H5 是 history 路由（URL 不带 `#`）。

## 启动命令（已实测部分）
- 缓存（WSL，前台运行，需保持这个进程）：
  `wsl.exe -d Ubuntu-22.04 -u root -- bash -lc "redis-server /etc/redis/credit.conf"`
  说明：配置已含 `bind 127.0.0.1`、`protected-mode yes`、`requirepass`；`--daemonize yes` 在 WSL 里会随 WSL 退出而消失，不要用。
- **一键启停（推荐）**：`powershell -NoProfile -ExecutionPolicy Bypass -File tools\start-all.ps1`（幂等：端口已在听就跳过），覆盖 Redis 6379 / 壳后端 8011 + 9000–9003 / 中台 8021 / LangGraph 2024 / 问答 UI 3000 / H5 8080 / 管理端 1619；结尾打印健康表并逐个打 HTTP，失败退出码 1。停止用 `tools\stop-all.ps1`（按端口 + 进程名白名单，不误杀别人的 node）。选项：`-NoRedis`、`-NoCheck`。日志落 `tools\logs\`。
  - 桌面也有双击入口：`桌面\start-all.bat` / `桌面\stop-all.bat`（只是转调上面两个 ps1 + `pause`；bat 内保持纯 ASCII，避免 cmd 编码问题；文件在仓库外，不进版本库）。
  - 脚本必须存成 **UTF-8 with BOM**：PS5 按 GBK 读无 BOM 脚本，中文字符串会吃引号导致整份解析失败。
  - 在**受限工具会话**里跑：`Start-Process` 拉起的 php-cgi 连不上本机 MySQL/Redis（`/health.php` 报 `database/redis: error`，见 `problem.md` P87）；会话内改用前台后台命令起 `tools\php84\php-cgi.exe -b 127.0.0.1:9000..9003 -c .\php.ini`，nginx 用 `tools\nginx\nginx.exe -p . -c conf\nginx.conf -g "daemon off;"`。**起完必须 `curl http://127.0.0.1:8011/health.php` 看到 `status: ok` 才算好。** 补充（P87 复测）：即使关掉沙箱权限、由 `Start-Process` 起，php-cgi 仍 503；同一 shell 直接跑 `php.exe public\health.php` 是 `ok`，所以差异在"是否经过 `Start-Process`"这条派生路径上，不是扩展或配置问题。
  - **LangGraph 冷启动约 25 秒**（实测日志 `Server started in 24.99s`，`agent.py` 导入占 8 秒）：判断 2024 是否就绪只能轮询端口/`/ok`，不能按 2 秒或固定 sleep 判定，否则会误报 DOWN 且日志为 0 字节（`problem.md` P88）。`start-all.ps1` 已改为轮询，langgraph 给 60 秒。
- 后端：`tools\start-backend.bat`（nginx 监听 8011 + 4 个 php-cgi 监听 9000–9003）；停止用 `tools\stop-backend.bat`。已不再使用 `php think run` 内置服务器（单线程会让 H5 首屏接口排队）。
  - nginx 配置：`tools\nginx\conf\nginx.conf`，root 指向 `crmeb-v8\backend\public`，upstream 轮询 9000–9003。
  - php.ini 已启用 opcache（`tools/php84/php.ini`）。
- 管理端：`crmeb-v8\frontend\admin` 下执行 `npm run dev`（默认 1619，/adminapi 代理 8011）
- H5：`crmeb-v8\frontend\uni-app` 下执行 `npm run dev:h5 -- --port 8080`（5173–5175 被系统拒绝绑定，改用 8080）
- 依赖安装：后端用 `tools/php.cmd tools/composer.phar install`；前端用 `npm install`
- 内置 MCP 工具缓存为空时（`eb_ai_mcp_server.server_key='builtin'` 的 `tools` 为 NULL），禁止在 Web 请求里触发同步，否则自调用 8011 回环 15–30 秒；用 `tools/php.cmd` 跑独立 CLI 脚本调用 `McpServerServices::syncTools(1)` 写入缓存。
- 识别服务（中台）：`cd middle-platform\recognition-api; .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8021`（改完代码必须重启才会生效，`/health` 200）
- 运维巡检：`powershell -NoProfile -ExecutionPolicy Bypass -File tools\ops-check.ps1`（6 项，失败退出码 1）；日志 `middle-platform\data\ops\ops-<日期>.log`，告警 `alerts.log`。
- 日志轮转：`powershell -NoProfile -ExecutionPolicy Bypass -File tools\rotate-logs.ps1`；计划任务 `CreditRecognitionLogRotate` 每日 03:30。
- 数据库备份：`powershell -NoProfile -ExecutionPolicy Bypass -File tools\backup-recognition.ps1`；计划任务 `CreditRecognitionBackup` 每日 03:00。
- 队列 / 定时 / 长连接：本轮不启动，仅记录命令

## 怎么测
- 第 1 轮：S1–S8 全部实测通过（S5 修复后复验），结果写进 `验证记录.md`。
- 第 2 轮起：质量评测必须是可重复脚本，逐字段比对人工标注基准集。
- 发现问题立即反馈并升级优先级，明确提醒用户修复；不静默降级、不自行压掉。

## 不许动
- 壳核心目录：`backend/app/`、`backend/crmeb/`、`backend/driver/` 公共部分、核心前端源码、安装 SQL。
- 自定义代码只放 `backend/modules/` 或独立中台目录；升级不能被覆盖。
- 已批准的例外：S5 页面级错误态补丁涉及 `frontend/uni-app/src/pages/index/index.vue`、`src/subpackage/diyComponents/pageDesign.vue`；登录页断点补丁涉及 `frontend/admin/src/pages/account/login/index.vue`（768→1200，用户批准方案 1）；升级时需保留/合并。
- 真实征信报告、密钥、证书不进仓库、不进日志、不进模型提示词。
- 不经批准不把报告原文交给第三方模型或存储。
- 不做批量采集、转售、跨用户共享报告。

## 峰值与边界（初值，实测后修正）
- 单文件 ≤20MB、≤100 页；并发 5；单份处理 ≤90 秒。
- 同一用户同时只允许 1 个处理中任务。
- 报告仅本人可见；所有查看与导出写审计日志。

## 质量口径
- 关键字段：校验通过的自动结果错误数必须为 0；校验不通过一律标"待确认"，不进自动通过集合。
- 其余字段：字段级准确率 ≥95%。
- 没有人工标注基准集就没有验收，第 2 轮必须先建。
