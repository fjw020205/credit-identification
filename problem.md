# problem.md

按时间倒序，最新的在最上面。每条含日期、现象、原因、处理、预防、版本节点。

## 2026-12-08 中台 recognition-api

### P27 前端 hydration 失败：浏览器自动翻译改写 DOM
- 现象：`localhost:3000` 报 `Hydration failed because the server rendered text didn't match the client`，差异是服务端中文“欢迎来到独立聊天室”与客户端英文 `Welcome to Standalone Chat`，且 `<h1>` 上多出 `_msttexthash` / `_msthash` 属性。
- 原因：Edge 的自动翻译在 hydration 前改写了 SSR HTML（加 `_msthash`、替换文本），React 比对失败；`_msthash` 是微软翻译的标记。
- 处理：在 `deep-agents-ui/src/app/layout.tsx` 的 `<html>` 加 `translate="no"`，并在 `<head>` 加 `<meta name="google" content="notranslate" />`；刷新后不再触发。
- 预防：本地开发页统一禁止自动翻译；遇到 `_msthash` 先怀疑浏览器翻译/扩展，再怀疑代码。
- 版本节点：未提交（`deep-agents-ui` 为独立 git 仓库，本地补丁）。

### P26 LangGraph 未热加载 agent.py，UI 回答“未找到任务文件”
- 现象：Deep Agents UI 能收发消息，但 Agent 回复“无法完成抽取（未找到任务文件）”，不调用任何中台工具。
- 原因：2024 端口的 `langgraph dev` 是 10:43 启动的旧进程，早于卡 7 对 `agent.py` 的修改；该服务不热加载图定义。
- 处理：结束旧进程后重启 `langgraph dev --port 2024`，再发同一问题，Agent 正常调用 `get_job_status` / `get_report_fields` / `list_uncertain_fields` 并回答“5000.00 元、第 1 页、无不确定字段”。
- 预防：改 `agent.py`、提示词或 skill 后必须重启 2024 并重跑冒烟（`/runs/wait` 或 UI 一条问答）；写进 README 与 WORK。
- 版本节点：未提交（2026-12-08）。

### P25 壳健康检查读 .env 报 INI 语法错误并泄露路径
- 现象：`health.php` 用 `parse_ini_file` 读 `backend/.env`，页面报 `syntax error, unexpected '!' ... on line 12`，并把绝对路径回显到响应里。
- 原因：CRMEB 的 `.env` 是 ThinkPHP 格式，值里带 `!`、`#` 等字符，不是标准 INI；PHP 警告受 `display_errors` 影响直接输出。
- 处理：改成逐行解析（识别 `[SECTION]` 与 `KEY = value`，去引号），健康检查恢复正常 200；对外不返回异常细节。
- 预防：壳侧读 `.env` 一律用框架 `Env` 或自写解析，不用 `parse_ini_file`；线上 `display_errors=Off`，避免路径与堆栈外泄。
- 版本节点：未提交（2026-12-08）。

### P24 200DPI PNG 拼出的扫描测试样本超过上传上限
- 现象：把 200DPI 页面渲染成 PNG 再插回 PDF，3 页生成 34.8MB，超过 20MB 上传上限，无法用来验证 OCR。
- 原因：PNG 无损、体积大，逐页嵌入 PDF 后没有再次压缩。
- 处理：测试样本改为 150DPI JPEG，3 页共 185KB；产品侧 20MB 上限保持不变。
- 预防：造扫描测试件统一用 JPEG；需要高分辨率时先压缩再嵌入，避免把测试件问题误判成上传逻辑 bug。
- 版本节点：未提交（2026-12-08）。

### P23 faiss-cpu 从 PyPI 直连下载长时间卡住
- 现象：`pip install faiss-cpu numpy` 停在 17.1MB 的 wheel 下载十余分钟无进展，命令只能转后台。
- 原因：PyPI 直连在本机网络下不稳定；`--timeout`/`--retries` 对持续低速下载帮助有限。
- 处理：停止后改用阿里云镜像 `https://mirrors.aliyun.com/pypi/simple/`，`faiss-cpu 1.16.1`、`numpy 2.5.5` 安装成功。
- 预防：`requirements.txt` 固定依赖；README 记录本次可用镜像与安装命令；大 wheel 安装失败先换镜像，不要反复重试直连。
- 版本节点：未提交（2026-12-08）。

### P22 模型输出为空/被截断导致 JSON 解析失败
- 现象：真实模型抽取时日志出现 `finish_reason=length`，随后 `LLM_TIMEOUT: 模型输出不是合法 JSON`；`usage` 显示 `reasoning_tokens=8192`，`content` 为空。
- 原因：`deepseek-flash` 默认开启思考，输出预算先被 reasoning 吃满；`max_tokens=4096/8192` 都不够，content 为空或截断。解析器也只接受纯 JSON，无法处理围栏外夹带的解释文字。
- 处理：请求体加 `"thinking": {"type": "disabled"}`，关掉思考后同样的提示词 672 token 完成；输出上限保留 8192；提示词限制数组条数与字段长度；解析器兼容 Markdown 围栏与前后解释文字。复跑成功。
- 预防：抽取类调用固定关闭思考；每次记录 usage（含 reasoning tokens），出现 `finish_reason=length` 记日志；解析器必须有围栏/夹带文字的用例。
- 版本节点：未提交（2026-12-08）。

### P21 模型调用期间查询任务报 database is locked
- 现象：卡 4 实跑时，任务仍在 `processing`，并发 `GET /v1/jobs/{id}` 返回 500，日志 `sqlite3.OperationalError: database is locked`。
- 原因：流水线把 `pages` 写入后未提交，就进入耗时十几秒的模型调用；写事务一直占着 SQLite 写锁，状态查询的审计写入拿不到锁。
- 处理：`replace_pages` 后立即 `commit()`；数据库连接 `timeout` 调到 10 秒；新增“模型调用期间另一连接写库”的回归测试。
- 预防：耗时外部调用前必须结束数据库事务；连接统一带等待超时；写操作集中在短事务内。
- 版本节点：未提交（2026-12-08）。

### P20 板块切分把“查询记录条数：2”当成标题
- 现象：卡 4 实跑返回的板块为 `报告头@1、信息概要@1、查询记录@1、信贷交易信息明细@2`，`查询记录` 页码错误。
- 原因：标题匹配只按关键词包含判断，数据行“查询记录条数：2”长度也在阈值内，被误判为板块标题。
- 处理：标题行不允许含冒号或数字；默认从“报告头”开始，未命中任何标题时整份归“全文”；新增回归测试。
- 预防：标题识别必须先排除数据行特征（冒号、数字）；板块切分用例固定断言板块顺序与页码。
- 版本节点：未提交（2026-12-08）。

### P19 电子版短文本页被判为扫描页，走 OCR 后因无密钥失败
- 现象：卡 3 单测里，含 `credit report page 1`（21 字符）的电子 PDF 上传后任务 `failed`、`OCR_FAILED`，而不是按电子页成功解析。
- 原因：`OCR_MIN_CHARS` 默认 30，文本长度低于阈值即视为扫描页；测试样本文字过短，触发了 OCR，而本机没有百度密钥。
- 处理：测试样本文字加长到阈值以上；把“短文本页会走 OCR、阈值可配”写进 README「最容易坏在哪」和 `.env.example`。
- 预防：规则化到 README 与配置说明；涉及 OCR 的测试必须显式覆盖“文本页不进 OCR”和“扫描页进 OCR”两种情况。
- 版本节点：未提交（2026-12-08）。

### P18 损坏 PDF 上传后临时文件删不掉（WinError 32）
- 现象：上传 `%PDF-1.7 broken content`，接口返回 500，日志尾部是 `PermissionError: [WinError 32] 另一个程序正在使用此文件`，位置在临时文件 `unlink()`。
- 原因：PyMuPDF 用文件路径打开损坏 PDF 时抛异常并仍有句柄未释放；Windows 上文件被占用就无法删除，清理代码又把原始错误盖掉。
- 处理：`inspect_pdf` 改为 `pymupdf.open(stream=path.read_bytes(), filetype="pdf")`，不再持有文件句柄；临时文件清理加 `try/except OSError`，清理失败不覆盖业务错误。修复后损坏文件正确返回 `FILE_CORRUPT`。
- 预防：Windows 上解析 PDF 一律用字节流；清理临时文件必须容错；损坏 PDF 用例已进 `tests/test_jobs.py`。
- 版本节点：未提交（2026-12-08）。

### P17 首次安装依赖时清华源返回 “No matching distribution”
- 现象：在 `middle-platform/recognition-api` 建好 `.venv` 后，用清华源安装 `fastapi` 报 `Could not find a version that satisfies the requirement fastapi<1.0,>=0.115 (from versions: none)`，本机 pip 24.3.1。
- 原因：该次请求清华源未返回可用索引（与 P9 的“镜像未同步”同类），不是版本约束写错。
- 处理：改用默认 PyPI 安装，成功装到 FastAPI 0.165.2 / uvicorn 0.56.0 / pydantic 2.14.4。
- 预防：本项目依赖安装命令固定写默认 PyPI（已记进 recognition-api 的 README）；镜像只在验证可用后再用。
- 版本节点：未提交（2026-12-08）。

## 2026-12-08 管理端

### P16 H5 首屏 8–10 秒白屏（误以为样式丢失）
- 现象：H5 首页打开后长时间只有 Logo、搜索框和底部 TabBar，轮播图、分类图标、商品区空白，看起来像“样式没了”；约 10 秒后才完整。
- 原因：PHP 内置服务器（`php think run`）单线程，H5 首屏 14 个接口串行排队；单请求还有约 0.75–1 秒的框架启动开销（autoload 80ms + ThinkPHP 初始化约 740ms），累计 8–10 秒。样式本身没有丢，14 个请求最终全部 200。
- 处理：后端改为 nginx（8011）+ 4 个 php-cgi（9000–9003）轮询，并在 `tools/php84/php.ini` 启用 opcache；启动脚本 `tools/start-backend.bat`。复测 FCP 2.6 秒、商品区 3.7 秒，并发 6 个接口总耗时 1.96 秒。
- 预防：本地后端统一走 `tools/start-backend.bat`，不再用 `php think run`；首屏验收固定看 FCP 与商品区出现时间，不以“页面有内容”代替。
- 版本节点：未提交（2026-12-08）。

## 2026-12-08 管理端

### P15 管理端登录后 30 秒超时（内置 MCP 回环）
- 现象：管理端登录后请求 `/adminapi/aiagent/options` 报 `Maximum execution time of 30 seconds exceeded`，错误定位 `RemoteMcpClient.php:260`；同日 warning 为 `MCP Server 请求失败: Operation timed out after 15000 milliseconds with 0 bytes received`。
- 原因：`eb_ai_mcp_server` 的 builtin 记录地址为 `http://127.0.0.1:8011/api/mcp`，指向同一个单线程 PHP 内置服务器；`tools` 缓存为空时 `autoSyncBuiltinTools()` 在 Web 请求内发起自调用，服务器被当前请求占住无法响应，候选地址各等 15 秒，累计 30 秒触发 fatal。
- 处理：用独立 CLI 进程执行 `McpServerServices::syncTools(1)`（临时脚本 + `tools/php.cmd`），把 57 个内置工具写入 `tools` 缓存；复测 `AgentChatService::options()` 耗时 61ms，`tool_count=57`。
- 预防：内置 MCP 工具缓存为空时不许经 Web 触发同步，必须走 CLI 独立进程；验收固定测 `/adminapi/aiagent/options` 响应 < 1 秒。
- 版本节点：未提交（2026-12-08）。

## 2026-12-08 登录页

### P14 登录页 814px 下布局溢出、不居中
- 现象：814px 宽时仍走 `>768` 的 swiper 布局，背景图左溢约 48px，logo 贴右边缘，登录卡片不居中。
- 原因：响应式断点设得过低，768–1200px 仍启用左侧 swiper；该区间宽度不足以同时容纳 swiper 和表单。
- 处理：把 `containerSamll`、swiper `v-if`、canvas 背景三处断点统一从 768 改为 1200；814px 下走 `containerBig`，卡片居中。
- 预防：登录页验收固定测 814/1024/1440 三档；核心前端补丁记录在 WORK.md 的已批准例外。
- 版本节点：未提交（2026-12-08）。

## 2026-12-08 收尾环境

### P13 Redis 不是 Windows 服务且监听 0.0.0.0
- 现象：Windows `Get-Service` 查不到 Redis；`netstat` 只有 `127.0.0.1:6379`；WSL 内进程为 `redis-server 0.0.0.0:6379`，`protected-mode no`。
- 原因：Redis 以 WSL 前台进程运行，未注册 Windows 服务；WSL 内默认绑 0.0.0.0。
- 处理：2026-12-08 已加固：配置文件 `/etc/redis/credit.conf`，绑定 `127.0.0.1`、`protected-mode yes`、32 位随机密码；PHP `PING` 成功，不带密码返回 `NOAUTH`；Windows `127.0.0.1` 可连，LAN 仍不可达。
- 预防：上线前必须换强密码、收紧绑定到 127.0.0.1 或加防火墙；把“绑定地址/密码/防火墙”加入上线检查清单。
- 版本节点：未提交（2026-12-08）。

### P11 WSL Redis 守护进程随 WSL 退出
- 现象：`redis-server --daemonize yes` 启动后 `PING` 返回 `PONG`，但过一会儿再连就 `Connection refused`。
- 原因：Redis 是 WSL 里的守护进程，WSL 在命令退出/空闲后整体停止，进程跟着消失；Windows 侧没有 Redis 服务。
- 处理：改为前台运行 `redis-server ...`，并保持该 WSL 进程不退出；启动命令已写进 README/WORK。
- 预防：本地启动文档不再使用 `--daemonize yes`；需要开机自启时再单独做 Windows 计划任务。
- 版本节点：未提交（2026-12-08）。

### P12 H5 5173–5175 绑定报 EACCES
- 现象：H5 启动报 `Error: listen EACCES: permission denied 127.0.0.1:5173`，换 5174 仍报错。
- 原因：本机系统拒绝 5173–5175 这几个端口绑定；Node 实测 8080/3001/4173 可用。
- 处理：H5 改用 `npm run dev:h5 -- --port 8080`，地址变为 `http://127.0.0.1:8080/`。
- 预防：启动前用 Node 绑一次端口；README/WORK 已改为 8080。
- 版本节点：未提交（2026-12-08）。

## 2026-12-08 中台接入

### P7 Next dev 用 127.0.0.1 打开时按钮无反应
- 现象：`http://127.0.0.1:3000` 页面能加载，但“Open Configuration”点击无反应；控制台无 JS 报错；Next 日志提示 `Blocked cross-origin request ... from "127.0.0.1"`，HMR WebSocket 握手失败。
- 原因：Next 16 dev 默认只允许 `localhost` 作为 dev origin，`127.0.0.1` 的 JS chunk 与 HMR 被拦截，hydration 中断。
- 处理：改用 `http://localhost:3000`；并在 `next.config.ts` 增加 `allowedDevOrigins: ["127.0.0.1"]`。
- 预防：README/WORK 写明优先用 localhost；验收时检查按钮 React props 是否存在，不只看页面 200。
- 版本节点：未提交（2026-12-08）。

### P8 LangGraph 在 Windows 缺 colorama 启动失败
- 现象：`langgraph dev` 启动到日志配置时报 `SystemError: ConsoleRenderer with colors=True on Windows requires the colorama package installed`。
- 原因：`structlog` 的 ConsoleRenderer 在 Windows 需要 colorama，`langgraph-cli` 未自动带入。
- 处理：`pip install colorama`，并写入 `requirements.txt`。
- 预防：Windows 启动验收固定跑一次 `langgraph dev`；requirements 保留 colorama。
- 版本节点：未提交（2026-12-08）。

### P9 依赖安装源与 peer 依赖冲突
- 现象：Yarn 官方源长时间卡在 Fetching；npm 报 `@eslint/js@10` 与 `eslint@9` 的 ERESOLVE；pnpm 报 `ERR_PNPM_OTHER_PM_EXPECTED`。
- 原因：外网源慢；npm 未按 yarn.lock 解析导致 peer 冲突；仓库 `packageManager` 指定 yarn。
- 处理：前端用 `npm install --legacy-peer-deps --registry=https://registry.npmmirror.com`；后端用官方 PyPI（清华源缺 `deepagents>=0.6.12`）。
- 预防：安装命令写进 README；新包先查官方源版本，不假设镜像已同步。
- 版本节点：未提交（2026-12-08）。

### P10 模型 ID 与口头名称不一致
- 现象：约定用 V4.1-Flash，但该 Key 的 `/models` 只返回 `deepseek-flash` 和 `deepseek-v4-pro`，`deepseek-v4.1-flash` 不可直接调用。
- 原因：供应商公开模型 ID 与产品称呼不一致。
- 处理：改用 `deepseek-flash`，禁用 `deepseek-v4-pro`；直接对话与 LangGraph 端到端均验证通过。
- 预防：配置模型前先请求 `/models`；把 ID 映射写进 README/WORK。
- 版本节点：未提交（2026-12-08）。

## 2026-12-08 第 1 轮壳安装

### P1 MySQL root 密码不可用
- 现象：用户提供的 root 密码登录被拒，无法直接建库。
- 原因：本机 MySQL root 密码与用户记忆不一致；MySQL 只保存密码哈希，无法反查。
- 处理：用可连通的账号新建 `crmeb` 库和 `crmeb@localhost` 专用账号，密码只写入 `backend/.env`。
- 预防：写进规则——新项目统一建专用账号，root 只用于一次性建库，不写入项目文件。
- 版本节点：未提交（2026-12-08）。

### P2 建表报 Invalid default value for 'add_time'
- 现象：安装到 `eb_system_route` 时失败，提示 `Invalid default value for 'add_time'`。
- 原因：MySQL 8 默认 `sql_mode` 含 `STRICT_TRANS_TABLES`、`NO_ZERO_DATE`，与 CRMEB 的建表 SQL 不兼容。
- 处理：执行 `SET PERSIST sql_mode='NO_ENGINE_SUBSTITUTION';` 后重跑安装。
- 预防：变成自动检查——启动前核对 `@@GLOBAL.sql_mode`，README 与 `WORK.md` 已写明该前置条件。
- 版本节点：未提交（2026-12-08）。

### P3 客户端一次执行多条 SQL 报 1064
- 现象：`CREATE USER ...; GRANT ...; FLUSH PRIVILEGES;` 一起执行，报 1064，错误位置指向第二条。
- 原因：客户端把多条语句当成一条发送，未逐条执行。
- 处理：改为每次只选中一条执行，或使用客户端的“执行脚本”模式。
- 预防：写进规则——安装文档中的 SQL 一律逐条执行，不整段粘贴。
- 版本节点：未提交（2026-12-08）。

### P4 前端启动路径写错
- 现象：`crmeb-v8\admin`、`crmeb-v8\view\uni-app` 不存在，npm 报 ENOENT。
- 原因：实际目录是 `crmeb-v8\frontend\admin` 和 `crmeb-v8\frontend\uni-app`。
- 处理：按实际目录启动，命令已写入 `WORK.md` 和 `README.md`。
- 预防：写进规则——启动命令必须先 `Test-Path` 校验目录，文档只写实测过的路径。
- 版本节点：未提交（2026-12-08）。

### P5 Redis 停止后接口静默返回空数据
- 现象：停止 Redis 后请求 `/api/v2/index`，仍返回 200 和空数据（`fastList: []`、`site_name: ""`），H5 首页空白。
- 原因：`CacheService::remember` 捕获异常后执行默认值；首页 `getDiyData` 的 catch 只在 APP-PLUS 设置错误态，H5 不处理。
- 处理：新增 `backend/modules/credit/` 的 RedisGuard，`/api`、`/adminapi` 在 Redis 不可用时返回 503；首页 `getDiyData` 失败设置 `errorNetwork`，PageDesign 显示具体错误并支持重新连接。
- 预防：S5 回归用例（Redis 停止→503+错误页；恢复→200+首页）；第 2 轮补 `/health`。
- 版本节点：未提交（2026-12-08）。

### P6 503 被 CORS 预检拦截，页面只显示“请求失败”
- 现象：后端已返回 503，但 H5 只显示“请求失败”，拿不到“缓存服务不可用”。
- 原因：503 提前返回未带 CORS 头；OPTIONS 预检也被 RedisGuard 拦成 503，浏览器拦截后续请求。
- 处理：503 响应加 `AllowOriginMiddleware::corsHeaders()`；OPTIONS 直接返回 200，不查 Redis。
- 预防：测试用例覆盖带 Origin 的 OPTIONS 与 GET；所有提前返回的错误响应统一带 CORS。
- 版本节点：未提交（2026-12-08）。
