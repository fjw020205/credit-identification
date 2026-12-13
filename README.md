# 二代征信报告识别（CRMEB 壳 + Deep Agents 中台）

> **做什么**：上传二代征信报告 PDF，自动抽出姓名、证件、账户、逾期、查询记录，标出每条内容的页码与可信度，导出前统一打码。
> **怎么做的**：CRMEB 商城壳负责用户、次数包、订单与支付；独立识别中台负责 PDF 解析、结构化抽取与问答；支付、短信、对象存储都做成可替换的适配层，换真实渠道只改配置。
> **完成度**：12 轮迭代；中台 130 条测试、问答 Agent 8 条测试全绿；H5 与微信小程序真机跑通“上传 → 识别 → 结果页 → 导出完整 PDF → 次数包/支付/退款”；唯一外部依赖是备案域名与合法域名。

当前版本 **v0.3.11**（第 12 轮已关轮）：CRMEB v8 商城壳 + Deep Agents 中台 + recognition-api 识别服务已串通，H5 与小程序真机都能完成“上传 → 识别 → 结果页 → 导出完整 PDF → 次数包/模拟支付/退款”。本轮补齐 T2 合规（迁移版本化、权限矩阵可复跑）、微信隐私授权（采用官方弹窗 + 页面指引入口）、导出完整报告（含明细与页码，页脚带导出流水号与时间）。卡上线的欠债只剩一条：备案 HTTPS 域名与合法域名（#20）；小程序每次改动需人工扫码预览（#21，属固有成本）。

## 系统架构

```mermaid
flowchart LR
  subgraph U["用户端"]
    MP["微信小程序<br/>uni-app 编译产物"]
    H5["H5 页面<br/>uni-app（Vite 8080）"]
  end

  subgraph S["CRMEB v8 商城壳（PHP 8.4 / ThinkPHP 8，8011）"]
    API["壳接口<br/>/api/v2/credit/*"]
    MOD["自研模块<br/>modules/credit_recognition<br/>上传 · 次数 · 订单 · 复核 · 导出代理"]
    ADM["管理端复核台<br/>Vue 3 + Vite 1619"]
  end

  subgraph D["壳侧数据"]
    DB[("MySQL 8.0.30<br/>crmeb / eb_* 144 表<br/>6 张识别表 + 迁移版本表")]
    RD[("Redis 6（WSL）<br/>缓存 / 频控")]
  end

  subgraph A["可替换适配层（一行 .env 切换）"]
    PAY["PaymentProvider<br/>mock / 微信支付"]
    SMS["SmsProvider<br/>mock / 阿里云短信"]
    STO["StorageProvider<br/>local / MinIO"]
  end

  subgraph C["识别中台 recognition-api（FastAPI 8021）"]
    PARSE["PDF 解析<br/>逐页文本 + 坐标"]
    OCR["扫描页 OCR<br/>百度高精度含位置 / RapidOCR"]
    EXT["分批结构化抽取<br/>DeepSeek，6 批"]
    CHK["校验 · 打码 · 页码绑定"]
    IDX["检索索引<br/>FAISS + bge-small-zh + BM25"]
    EXP["导出结果 PDF<br/>打码 + 页脚流水号"]
  end

  subgraph G["问答 Agent"]
    LG["deepagent-backend<br/>LangGraph 2024 / assistant credit"]
    UI["deep-agents-ui 3000"]
  end

  STORE[("middle-platform/data<br/>SQLite · 上传 PDF · 向量索引<br/>PDF 24h / 结果 30 天")]

  MP --> API
  H5 --> API
  ADM --> MOD
  API --> MOD
  MOD --> DB
  MOD --> RD
  MOD -->|HTTP 调中台| PARSE
  MOD --> PAY
  MOD --> SMS
  PARSE --> OCR --> EXT --> CHK --> EXP
  PARSE --> STORE
  PARSE --> STO
  CHK --> IDX
  UI --> LG
  LG -->|检索工具| IDX
```

- 壳只通过 HTTP 调中台，核心目录零改动；中台代码不放进 `crmeb-v8/`。
- 支付、短信、对象存储都是接口 + 两套实现，换真实渠道只改 `.env`，业务代码不动。
- 原文只在本机/中台数据目录按页留存，导出与聊天全程打码，不含 OCR 逐行。

## 仓库范围

本仓库（`github.com/fjw020205/credit-identification`）包含：全部文档（`WORK.md`、`spec.md`、`problem.md`、`验证记录.md`、`docs/`）、识别中台 `middle-platform/recognition-api`、问答 Agent `middle-platform/deepagent-backend`。

**不在仓库内、需要单独获取的部分：**

- `crmeb-v8/`：CRMEB v8 商城壳（含本项目的前端页面与后端模块）。它是独立 git 仓库，remote 指向上游 `gitee.com/ZhongBangKeJi/CRMEB`；本项目对它的改动只存在于本机工作副本（提交 `c01a25c6`，tag `v0.3.11`），没有推送上游，主仓库 `.gitignore` 因此忽略该目录。
- `middle-platform/deep-agents-ui/`：独立 git 子项目。
- `middle-platform/data/`、各处 `.env`、真实报告与脱敏样本：按 `.gitignore` 只留本地，不入库。

所以克隆本仓库可以读到全部设计、结论与踩坑，并跑中台与测试；要复现完整链路（登录 → 次数包 → 支付 → 小程序上传识别），还需要一份 CRMEB v8 壳，并把 `backend/modules/credit_recognition/` 放进去。

## 怎么跑起来

```powershell
# 一键拉起全部本地服务（幂等，结尾打印健康表；覆盖 Redis/壳后端/中台/LangGraph/问答UI/H5/管理端）
powershell -NoProfile -ExecutionPolicy Bypass -File tools\start-all.ps1
# 停止全部：powershell -NoProfile -ExecutionPolicy Bypass -File tools\stop-all.ps1

# 也可以只起壳后端（nginx 8011 + 4 个 php-cgi 9000–9003，同时拉起识别服务 8021）
tools\start-backend.bat
# 停止：tools\stop-backend.bat
# 窗口不能关，关掉即 8011 全部 502；要无窗口常驻用 tools\run-services-hidden.ps1

# 管理端（1619，/adminapi 代理到 8011）
cd crmeb-v8\frontend\admin
npm run dev

# H5（8080；5173–5175 被系统拒绝绑定）
cd crmeb-v8\frontend\uni-app
npm run dev:h5 -- --port 8080
```

Redis（WSL）：

```powershell
wsl.exe -d Ubuntu-22.04 -u root -- bash -lc "redis-server /etc/redis/credit.conf"
```

Redis 配置在 `/etc/redis/credit.conf`（`bind 127.0.0.1`、`protected-mode yes`）；密码在 `backend/.env` 的 `REDIS_PASSWORD`，不写入仓库。

Redis 登录自启：计划任务 `CreditRecognitionRedis`（隐藏窗口）调用 `tools/start-redis.ps1`（从 `.env` 读密码，已在运行则跳过）。`CreditRecognitionOpsCheck` 每小时 + 登录后 2 分钟巡检，`CreditRecognitionBackup` / `CreditRecognitionLogRotate` 每日 03:00 / 03:30，全部隐藏窗口运行。

数据库：MySQL 8.0.30，库 `crmeb`，表前缀 `eb_`；账号和密码在 `backend/.env`，不写入仓库。必须保持：

```sql
sql_mode = NO_ENGINE_SUBSTITUTION
```

首次安装可用 `tools/install_crmeb.ps1`，数据库密码和 Redis 密码通过参数传入；Redis 密码必须与 `/etc/redis/credit.conf` 一致。

## 中台（Deep Agents）

```powershell
# 后端（2024）
cd middle-platform\deepagent-backend
.\.venv\Scripts\langgraph.exe dev --port 2024

# UI（3000）
cd middle-platform\deep-agents-ui
npm run dev
```

- UI：`http://localhost:3000`（用 `localhost` 最稳；`127.0.0.1` 已加 `allowedDevOrigins`）
- 后端：`http://127.0.0.1:2024`，Assistant ID `credit`
- UI 配置：Deployment URL 填 `http://127.0.0.1:2024`，Assistant ID 填 `credit`，LangSmith Key 留空
- 模型：`deepseek-flash`（该 Key 还开放 `deepseek-v4-pro`，按约定禁用）
- Key：只放 `middle-platform/deepagent-backend/.env`，该文件已 gitignore

## 识别服务（recognition-api，8021）

```powershell
cd middle-platform\recognition-api
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8021
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\upload_pdf.py 报告.pdf --out result.json
```

- 接口：`/health`、`/v1/jobs`、`/v1/reports/{job_id}`、`/v1/reports/{job_id}/blocks`（原文块 + `ocr_lines` 逐行置信度）、`/v1/search`、`/v1/search/samples`。
- 检索：页内约 300 字子块入 FAISS/BGE 向量库，命中后同时返回整页 `parent_text`；向量不可用自动降级 BM25。
- 向量模型必须预先下载到本地目录（当前 `middle-platform/data/models/bge-small-zh-v1.5`），路径写进 `.env` 的 `EMBEDDING_MODEL`；**请求期不联网下载**，模型没落盘就只用 BM25。
- 密钥（DeepSeek、百度 OCR）只放 `recognition-api/.env`，不写进文档、不进日志。
- 扫描件 OCR 用百度高精度含位置版（`accurate`）：按坐标把同一水平行的单元格合并（列间距大用 `|`），表格行不会再被拆成一行一个单元格；该版本配额低于基础版，批量测试前先看额度。

## 征信识别 H5（第 3 轮）

```powershell
# 建表 / 升级（幂等；带版本表 eb_credit_recognition_schema，迁移 001=6 张表+种子、002=复核四列）
tools\php.cmd crmeb-v8\backend\modules\credit_recognition\scripts\install_tables.php
# 看已应用版本
tools\php.cmd crmeb-v8\backend\modules\credit_recognition\scripts\install_tables.php --status
# 回滚到指定版本（不带 --yes 只打印将执行的语句，不改库）
tools\php.cmd crmeb-v8\backend\modules\credit_recognition\scripts\install_tables.php --rollback=002
```

- 配置：`crmeb-v8/backend/.env` 的 `[RECOGNITION]`（`BASE_URL` 默认 `http://127.0.0.1:8021`、`API_KEY` 可空、`USER_PREFIX`）。
- 页面：`http://127.0.0.1:8080/pages-modules/credit_recognition/index`（需登录；H5 是 history 路由，不带 `#`）。
- 接口：`/api/v2/credit/upload|job/{id}|report/{id}|quota`，壳只通过 HTTP 调中台，核心目录零改动。
- 次数：新用户送 1 次，上传成功扣 1，失败自动退回，同文件哈希不重复扣；次数为 0 时可在 H5 购买次数包（演示支付）。
- 删除：`DELETE /api/v2/credit/report/{job_id}`，删除本人报告；处理中不可删。
- 导出：`GET /api/v2/credit/export/{job_id}` 返回**完整结果 PDF**（核心字段带页码与状态、需复核项、风险解读、识别提示、10 个明细板块逐条带页码、免责声明、每页页脚“第 X / Y 页”）；全程脱敏（证件号/手机号/卡号），**不含报告原文与 OCR 逐行**。
- 失败重试：同一失败文件再次上传会重置原任务并重跑，不再被哈希幂等挡住。
- 验收：`验证记录.md` S68–S77、第 4 轮 S79 起。

## 小程序端与域名

```powershell
cd crmeb-v8\frontend\uni-app
npm run build:mp-weixin
```

- 产物：`crmeb-v8/frontend/uni-app/dist/build/mp-weixin`，用微信开发者工具导入该目录。
- appid：`manifest.json` 的 `mp-weixin.appid` 已填 `wx268d24026b15198d`，编译进 `project.config.json`；换项目时改这里并重新编译。
- 本地开发：开发者工具 → 详情 → 本地设置 → 勾选「不校验合法域名、web-view（业务域名）、TLS 版本以及 HTTPS 证书」，即可直接请求 `http://127.0.0.1:8011`，不需要备案域名。
- 真机预览：手机打开预览版 → 右上角菜单 → 开发调试 → 开启调试模式，同样跳过域名校验。
- 真机选择文件：需在公众平台《用户隐私保护指引》声明“选择文件”并通过审核（**本项目已完成**）。隐私授权交给**微信官方弹窗**：未授权账号进登录页时微信会自己弹框，同意之后才会调用文件选择；上传页底部提供「查看《用户隐私保护指引》」入口（`wx.openPrivacyContract`）。曾自绘弹窗并注册 `wx.onNeedPrivacyAuthorization`，真机实测它没有生效机会（登录页先触发授权、用户已同意），已删除，原因见 `problem.md` P84。
- 真机联网前提：手机与电脑同一 Wi-Fi；把 `.env.development` 的 `UNI_APP_API_URL` 改成 `http://<电脑局域网 IP>:8011`（`localhost` 在手机上指向手机自己）；Windows 防火墙需放行 8011。
- 生产配置（上线前必须，演示阶段不需要）：

| 配置项 | 位置 | 要求 |
|---|---|---|
| request 合法域名 | 微信公众平台 → 开发管理 → 开发设置 → 服务器域名 | `https://api.example.com`，已备案，CA 签发证书 |
| uploadFile 合法域名 | 同上 | 同上 |
| downloadFile 合法域名 | 同上 | 同上 |
| 业务域名（web-view） | 同上 | H5 页面域名，需上传校验文件 |
| HTTPS 证书 | 服务器 | 必须 CA 签发，不能自签；端口 443，不能带端口号 |

- 本地 HTTPS 演示（**未做**，方案备查；优化 #43）：`mkcert` 生成 `credit.local` 证书、nginx 443 反代 8011，只用于 H5；小程序不认自签证书，过不了微信校验，因此真机仍用调试模式。当前 `tools/nginx` 没有 443 配置与证书文件。

## 中台新增接口（第 4 轮）

- `DELETE /v1/reports/{job_id}`：删除原文、结果、索引与关联样本，留审计，返回 204。
- `GET /v1/reports/{job_id}/export.pdf`：导出完整结果 PDF（核心字段带页码与状态、需复核项、风险解读、识别提示、10 个明细板块逐条带页码、免责声明、页脚“第 X / Y 页 · 导出流水 A<审计 id> · 导出时间”）；全部经 `mask_text` 打码，不含报告原文与 OCR 逐行，流水号可在审计表回查导出人与时间。
- `GET /v1/reports/{job_id}`：响应新增 `risk: {points, disclaimer, generated_at}`。

## 抽取分批与 completion 上限（第 7 轮）

- 大报告按 6 批抽取：头部、信贷明细、担保/追偿、公共/查询、声明、术语；小报告仍单次调用。
- 合并时按业务键去重，担保/追偿的别名字段（如 `contract_id` / `guarantee_contract_id`）不会造成重复。
- 声明按全页“本人声明/异议标注”关键词扫描，页码取真实页。
- 担保笔数按担保明细条数对齐（含担保责任与其他相关还款责任）；信贷账户数、查询条数不做回填，明细漏抽会保留警告。
- 重跑命令：`cd middle-platform\recognition-api; .\.venv\Scripts\python.exe scripts\reprocess_job.py --job-id j_xxx`。

## 管理端复核台（第 5 轮）

- 入口：`http://127.0.0.1:1619/admin/creditRecognition/review`，侧边栏“征信复核”。
- 菜单与权限节点：`tools\php.cmd crmeb-v8\backend\modules\credit_recognition\scripts\install_menu.php`（幂等）。
- 表字段：`review_status`、`review_note`、`reviewed_by`、`reviewed_at`，由 `scripts\install_tables.php` 幂等补齐。
- 功能：按任务/复核状态筛选，查看 10 个核心字段、页码、风险解读，填写备注并标记已复核/退回。
- 普通管理员需在角色权限里勾选“征信复核”菜单及 3 个接口节点。

## 结果页明细与原文（第 6 轮）

- 结果页展示 10 个板块：报告信息、个人信息、信贷汇总、信贷明细、追偿、担保、公共记录、查询、声明、术语表。
- 信贷明细按 19 个键横向滚动展示；术语表、查询记录等按表格展示。
- “原文按页”调用 `GET /api/v2/credit/blocks/{job_id}`，按页聚合 words，共 15 页可翻页。
- 小程序端：`cd crmeb-v8\frontend\uni-app; npm run build:mp-weixin`，产物在 `dist\build\mp-weixin`；开发调试用 `npm run dev:mp-weixin`，产物在 `dist\dev\mp-weixin`。
- 小程序 appid 已配置；合法域名属上线前配置（欠债 #20）；隐私授权走微信官方弹窗（`__usePrivacyCheck__: true`），上传页提供「查看《用户隐私保护指引》」入口。

## 聊天 PII 打码（第 5 轮）

- `middle-platform/deepagent-backend/pii.py`：证件号保留前 6 后 4，手机号保留前 3 后 4，16–19 位卡号保留前 4 后 4。
- Agent 所有工具输出经 `_dump()` 统一打码；金额、日期、页码不处理。
- 测试：`cd middle-platform\deepagent-backend; .\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_pii.py" -v`。
- 全量测试（包括提示词预算守卫）：先 `pip install pytest`，再 `.\.venv\Scripts\python.exe -m pytest tests -q`。

## 提示词预算与 OCR 行置信度（第 10 轮）

- 问答 Agent 只加载 `prompts/agent_chat_system_prompt.md`（721 字符）；抽取长提示词仅供 recognition-api，单轮输入从 7568 降到 1236 tokens。
- Deep Agents 内置文件/子 Agent 工具已用 `HarnessProfile` 排除，6 个业务工具全部保留；改提示词后要重启 2024。
- 扫描页逐行文本与置信度写入 `ocr_lines` 表；`GET /v1/reports/{job_id}/blocks` 返回 `ocr_line_count` 与 `ocr_lines`（页码/行号/文本/置信度/坐标，文本已打码）。
- 低置信度行（<90%）带 `needs_review`、`suggested_text`、`review_reason`，`review_count` 为待复核行数；`suggested_text` 只对“数字串里混入易混字母”的行给建议值，不覆盖原文（v0.3.13）。

## 外部依赖适配层与模拟支付（第 11 轮）

- 壳侧 `backend/modules/credit_recognition/provider/`：`PaymentProvider`、`SmsProvider`、`Factory`；mock 与真实实现各一套。
- `.env` 一行切换：`PAY_DRIVER=mock|wechat`、`SMS_DRIVER=mock|aliyun`；`MOCK_PAY_SECRET` 只用于本地演示。
- 支付状态机：待支付 → 支付中 → 已支付 → 已退款；回调 HMAC-SHA256 验签、±300 秒时间窗、nonce 防重放、`notify_id` 唯一键 + 事务幂等；退款只在次数未使用时允许。
- 短信：60 秒/号、10 条/日/号、30 条/日/IP、5 分钟有效、错 5 次锁 15 分钟、一次性 ticket；mock 固定 `123456`。
- H5：`packages.vue`（次数包 + 手机号验证）、`pay.vue`（模拟收银台 + 退款演示）。
- 接口：`GET /api/v2/credit/packages`、`POST /api/v2/credit/orders`、`POST /api/v2/credit/orders/{no}/mock-confirm`、`POST /api/v2/credit/pay/mock/notify`（免登录、验签）等。
- 验收：`tools\php.cmd crmeb-v8\backend\modules\credit_recognition\scripts\verify_billing.php`（14 项，收尾复跑 14/14 通过）。
- H5 构建产物 4 页（`index/result/packages/pay`）在 `crmeb-v8\backend\public`，未纳入壳仓库提交；“登录 → 次数包 → 获取验证码 → 下单 → 模拟支付 → 退款”的浏览器点击全流程已复测通过（`验证记录.md` S141、S156），导出 PDF 的页面点击也已在 H5 验过（S155）。
- 直达 H5 页面要写全路径：`/pages-modules/credit_recognition/result/index?job_id=xxx`（少写 `/index` 会被路由当不存在并重定向首页，P81）；链接以 `routes.js` 为准。
- H5 “载入示例报告（开发用）”走同源 `/static/credit_sample.pdf`（后端静态文件不带 CORS 头，跨源下载会被浏览器拦，P82）；小程序端仍用 `HTTP_REQUEST_URL + '/credit_sample.pdf'`。
- `crmeb-v8/frontend/uni-app/.env.development` 入库值是 `http://localhost:8011`；**真机预览必须临时改成电脑局域网 IP（手机访问不到 localhost），改完不要提交**。
- 真实边界：没有企业商户号，微信支付/阿里云短信只做配置校验与离线签名测试；不会声称真实扣款或真实短信到达。

## 对象存储（第 11 轮，中台）

- `STORAGE_DRIVER=local|minio`；MinIO 走 S3 协议，代码与云 OSS 基本一致。
- 本机起 MinIO（二选一）：`docker run -d -p 9000:9000 -p 9001:9001 -e MINIO_ROOT_USER=minio -e MINIO_ROOT_PASSWORD=minio123 minio/minio server /data --console-address ":9001"`，或下载 `minio.exe` 后 `minio.exe server .\data --console-address ":9001"`。
- `.env` 配 `MINIO_ENDPOINT=127.0.0.1:9000`、`MINIO_ACCESS_KEY`、`MINIO_SECRET_KEY`、`MINIO_BUCKET=credit-reports`；缺项时服务启动即报错。
- 当前默认 `local`，MinIO 适配层用 Fake 客户端测试；未起真实 MinIO 服务。

## 怎么测

1. 打开 `http://127.0.0.1:8011/`、`http://127.0.0.1:1619/admin/`、`http://127.0.0.1:8080/`，均应返回 200。
2. 管理端用 `admin` 登录；密码不入库，首次安装时由 `tools\install_crmeb.ps1` 的参数设定（改的就是 `crmeb-v8\backend\.env` 里的库账号），上线前必须修改。
3. H5 首页应渲染出搜索、分类、商品列表，主要接口无 500。
4. 逐条验收结果见 `验证记录.md`，规格见 `spec.md`。
5. 真实报告测试必须先本地脱敏，再进链路：
   `python tools/mask_credit_report.py --input 原报告.pdf --output 脱敏.pdf`
   要求输出 `leaked_values 0`、`leftover_name_lines 0`；原报告不得送百度 OCR。
6. 基准评测（中台 8021 运行时）：
   `cd middle-platform\recognition-api; .\.venv\Scripts\python.exe evaluation\run_benchmark.py --benchmark evaluation\benchmark.json`
   3 份样本（1 份脱敏真实 + 2 份合成），全部 PASS 才算通过；页数、`mode`、字段值、明细条数任一不符即退出 1。
   脱敏真实样本 `evaluation\fixtures\masked-real.pdf` 按 `.gitignore` 只留本地、不入库；全新克隆只能跑 2 个合成样本，3/3 需本机保留该 PDF。
7. 中台单测：`cd middle-platform\recognition-api; .\.venv\Scripts\python.exe -m pytest -q`（130 条；导出与打码用例在 `tests/test_export_pdf.py`、`tests/test_masking.py`，低置信度复核用例在 `tests/test_ocr_lines.py`，检索同页去重在 `tests/test_search.py`）。`/v1/search` 会按整页原文收敛同页重复命中后再取 `top_k`，所以返回条数可能少于 `top_k`（这是预期，不是失败）。
8. 壳侧验收脚本：
   - `tools\php.cmd crmeb-v8\backend\modules\credit_recognition\scripts\verify_billing.php`（支付/短信 14 项）
   - `tools\php.cmd crmeb-v8\backend\modules\credit_recognition\scripts\verify_admin_permission.php`（无权限管理员 5 项，脚本自建临时账号并清理）
   - `tools\php.cmd crmeb-v8\backend\modules\credit_recognition\scripts\install_tables.php --status`（看迁移版本；`--rollback=002` 不带 `--yes` 只打印）

## 运维：备份、巡检、日志（第 9 轮）

- 数据库备份：`tools\backup-recognition.ps1`，计划任务 `CreditRecognitionBackup` 每日 03:00，保留 7 份在 `middle-platform\data\backups`；恢复演练 `scripts\backup_db.py --restore-check-only`。
- 健康巡检：`powershell -NoProfile -ExecutionPolicy Bypass -File tools\ops-check.ps1`，检查 8021 `/health`、8011 `/health.php`、H5 8080、管理端 1619、Redis `PING`、备份任务结果；日志 `middle-platform\data\ops\ops-<日期>.log`。
- 告警：巡检失败退出码 1，并追加 `middle-platform\data\ops\alerts.log`；设置 `OPS_ALERT_WEBHOOK` 后按地址自动适配——飞书/Lark 自定义机器人 `{"msg_type":"text","content":{"text":"..."}}`，企业微信机器人 `{"msgtype":"text","text":{"content":"..."}}`，其他地址发 `{"text":"..."}`。
- 日志轮转：中台 `middle-platform\data\logs\recognition.log` 进程内轮转（5MB × 5）；壳日志超过 7 天由 `tools\rotate-logs.ps1` 压缩到 `runtime\log\archive\yyyyMM`，归档 30 天、巡检日志 14 天。
- 计划任务：`CreditRecognitionOpsCheck` 每小时 + 登录后 2 分钟、`CreditRecognitionRedis` 登录时、`CreditRecognitionLogRotate` 每日 03:30；均隐藏窗口运行。

## 回滚与界面可测点

**回滚：按改动类型选一条，不要混着做**

| 改了什么 | 怎么退 | 会丢什么 |
|---|---|---|
| 数据库表结构 | `tools\php.cmd crmeb-v8\backend\modules\credit_recognition\scripts\install_tables.php --rollback=NNN`（先不带 `--yes` 干跑看语句） | 该版本新增的列/表，以及已写入的业务数据 |
| 中台代码 | `git checkout <上一个 tag>` → 重启 8021（tag 列表 `git tag -l`，当前 `v0.3.11`） | 该 tag 之后的中台功能 |
| 壳侧模块 | 回退 `crmeb-v8` 本地提交（当前 `c01a25c6`，tag `v0.3.11`）→ `tools\stop-backend.bat` 再 `start-backend.bat` | 该提交之后的前端/接口改动 |
| 小程序或 H5 产物 | 重新编译（`npm run dev:mp-weixin` / `npm run dev:h5`），产物目录会被清空重建 | 无，产物可再生 |
| 数据本身 | `tools\backup-recognition.ps1` 的备份在 `middle-platform\data\backups`（保留 7 份），恢复演练用 `scripts\backup_db.py --restore-check-only` | 备份时间点之后的数据 |

顺序固定：停服务 → 回代码 → 跑迁移回滚 → 起服务 → 复跑 `验证记录.md` 里对应该版本的用例。**不要先跑迁移回滚再回代码**，老代码遇到新表会直接 500。

**界面可测点（改过界面就过一遍）**

- H5 375 / 414 宽度：结果页 10 个板块不破版；横向滚动只出现在信贷明细表格内部，页面本身不出现整页横向滚动。
- 小程序：结果页“原文按页”与“OCR 逐行”展开后不遮挡底部按钮，折叠状态能正常收回。
- 深色模式：CRMEB 模板不提供，本项目不支持也不宣称支持；验收时不测这一项。

## 默认账号与数据

- 管理员：`admin`（密码不入库，安装时设定）；普通复核员：`reviewer`（角色「征信复核员」，仅征信复核菜单；本地测试账号，密码临时设置，上线前删除或改密）。
- 数据库：`crmeb`，144 张表，字符集 `utf8mb4`。
- Redis：`127.0.0.1:6379`，DB 0，密码在 `backend/.env`。

## 最容易坏在哪

1. MySQL `sql_mode` 被改回严格模式 → 建表报 `Invalid default value for 'add_time'`。
2. Redis 没启动 → 页面显示“缓存服务不可用，请稍后重试”和“重新连接”，接口返回 503；`/health.php` 也会返回 503。
3. 前端目录是 `frontend/admin`、`frontend/uni-app`，不是 `admin` / `view`。
4. 改了中台代码没重启 8021 → 仍按旧逻辑抽取（表现为只调用一次模型、结果与分批预期不符）；导出类改动同样会沿用旧格式（第 12 轮踩过，见 `problem.md` P77）。
5. `backend/.env` 被覆盖或数据库密码变更 → 登录与接口 500。
6. 端口 8011 / 1619 / 8080 / 3000 / 2024 被占用 → 启动失败；5173–5175 在本机会报 `EACCES`，直接用 8080。
7. 中台 UI 用 `127.0.0.1` 访问可能触发 Next dev 跨域拦截；优先用 `http://localhost:3000`。
8. 中台后端 2024 未启动或模型 ID 写错 → UI 能打开，但发消息报错；先用 `curl http://127.0.0.1:2024/ok` 确认。
9. 向量模型没下载到 `EMBEDDING_MODEL` 指向的本机目录 → 检索静默降级 BM25（`/v1/search` 的 `vector_used=false`）；首次检索要加载模型，约 5 秒。

## 文档

- `spec.md`：滚动规格、各轮流程检查与当前状态；现行欠债与优化编号以 `WORK.md` 为准。
- `WORK.md`：环境事实、启动命令、边界与质量口径。
- `验证记录.md`：逐轮实测记录。
- `problem.md`：踩坑与预防。
- `docs/`：按轮次编号，`第01轮`～`第11轮`；第 10 轮为质量线，第 11 轮为外部依赖适配层。
