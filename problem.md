# problem.md

按时间倒序，最新的在最上面。每条含现象、原因、处理、预防、版本节点。

## 第 12 轮 T2 合规、隐私弹窗与完整导出

### P89 `problem.md` 被命令输出覆盖成 1 行，652 条历史记录瞬间没了
- 现象：排查启动问题时读 `problem.md`，只剩一行英文 `[!] Some services are NOT ready - check the table above and tools\logs\ (shell database/redis error = P87)`；`git diff --stat` 显示 `653 +---`、652 行删除。
- 原因：不是脚本写的——`tools\*.ps1` / `*.bat` 里没有任何指向 `problem.md` 的重定向；是某次把命令输出用 `>` 写进了这个文件（`>` 会截断，`>>` 才是追加）。这类操作在 `git status` 里只表现为一个 `M`，不点开看不会发现内容已经没了。
- 处理：`git checkout -- problem.md` 恢复（65402 字节）；工作区当时其余改动未受影响，恢复后 `git status` 只剩本轮 5 个有意的 modified。
- 预防：① 保存命令输出一律用 `>>` 或用 `Out-File -Append`，不要用 `>`；② 收尾前固定看一眼 `problem.md` 的字节数/首行（本次是靠"读出来只有一行"发现的，纯属侥幸）；③ `problem.md`、`WORK.md`、`spec.md` 这类记录文件只允许 Edit 追加，不允许整体重定向写入。
- 版本节点：v0.3.13 之后（工作区，未提交）。

### P88 LangGraph 冷启动要 25 秒，脚本按 2 秒判定就报 DOWN
- 现象：桌面/终端跑 `tools\start-all.ps1`，健康表里 `langgraph 2024` 显示 `DOWN 000`、日志 `tools\logs\langgraph.err.log` 是 **0 字节**；但同一台机器手工跑 `.\.venv\Scripts\langgraph.exe dev --port 2024` 能正常起来，`/ok` 返回 200。
- 排查：① 先确认可执行文件与 CLI 本身没问题——`langgraph.exe --help` 正常；② 用 `Start-Process` 指到临时端口 2025，进程 `HasExited=False`（没崩），但 6 秒时端口仍未监听；③ 抓成功启动的日志，发现关键行 `Server started in 24.99s`，其中 `_graph_from_spec` 导入 `agent.py` 就用了 8 秒——**冷启动约 25 秒**；④ 脚本里 `Start-Svc` 启动后固定 `Start-Sleep -Seconds 2`，2 秒内不可能监听，于是被后续检查判成 DOWN，且此时进程还在初始化阶段，重定向日志尚未 flush，所以看到 0 字节。
- 原因：用"固定短睡眠"代替"等就绪"，对启动耗时长的服务必然误报；日志为空并不是进程没起，而是输出还在缓冲里。
- 处理：`Start-Svc` 增加 `-waitSeconds`，改成**轮询端口直到超时**；langgraph 单独给 60 秒。仍失败时打印该服务 err 日志尾部 8 行，并给出前台手工启动命令与"先查残留进程"的提示。实测改动后 2024 一次拉起、`/ok` 200。
- 预防：**判服务就绪一律用"轮询端口/健康接口 + 超时"，不用固定 sleep**；对启动慢的服务（LangGraph 25 秒、Next 首次编译更久）超时给足；失败时必须把日志尾部打出来，否则 0 字节日志会把人带向"进程没启动"的错误方向。
- 版本节点：v0.3.13 之后（工作区，未提交）。

### P87 从工具会话里用 Start-Process 拉起 php-cgi，健康检查整片 degraded
- 现象：`tools\start-all.ps1` / `start-backend.ps1` 跑完提示“Backend started”，8011 通了、页面也出得来，但 `GET /health.php` 返回 `503 {"database":"error","redis":"error"}`。
- 排查（先排除假设，再下结论）：① 怀疑扩展没加载——`php -S` 从项目根跑同一个 `health.php` 返回 `ok`，且探针显示 `pdo_mysql: yes / redis: yes / extension_dir: ext`，排除；② 怀疑工作目录——给 `Start-Process` 加 `-WorkingDirectory php84` 并显式 `-d extension_dir=<绝对路径>` 后**依旧 503**，排除；③ 关键对照实验：用 `Start-Process` 起 `php.exe` 跑同一个探针脚本，输出**完全为空**，而在同一 shell 里直接跑同样的命令是 `mysql: ok / redis: true`。差异只在“是否经过 `Start-Process`”这条路径上。
- 原因：工具会话（受限会话）里由 `Start-Process` 拉起的子进程能监听、能处理请求，但连不上本机 3306/6379。桌面双击 `start-backend.bat` 或计划任务启动不受影响（那两条路径历史健康检查一直是 `ok`）。
- 处理：会话内改为**前台直接起 4 个 php-cgi**（`.\php-cgi.exe -b 127.0.0.1:900x -c .\php.ini`，工作目录 `tools\php84`）作为后台命令，8011 立刻恢复 `status: ok`；脚本顺手把工作目录固定到 `php84` 并显式传 `extension_dir`，去掉对调用者 cwd 的隐式依赖（不是本次病灶，但更稳）。
- 预防：**“端口在听”不等于“服务好了”**——起完必须打一次 `/health.php` 看 `database` 与 `redis` 是否都 `ok`；`start-all.ps1` 已把这条做进结尾自检，失败时打印本条编号和替代起法。会话内起壳后端一律用前台后台命令，不要用 `Start-Process`。
- 版本节点：v0.3.13（运维动作 + 启停脚本，业务代码零改动）。

### P86 分批抽取时“说明/术语”页只有最后两页能进模型，中间的静默丢页
- 现象：分批抽取会按板块分组（报告头 / 信贷明细 / 担保追偿 / 公共查询 / 声明），`术语与说明` 不在任何一组里；术语兜底只取 `pages[-2:]`。当说明页夹在中间（例如 8 页报告里第 5 页是“说明”），这一页从来没被送进模型，结果里也不会有术语条目——**没有任何提示，属于静默失败**。
- 原因：分组表是按“要抽的板块”写的，术语走了独立的尾部兜底分支；两者都假设“说明页一定在最后”，与真实版式（有的报告说明在查询记录之前）不符。同时提示词构建处的超长截断只往文本里插一句“（文本过长已截断）”，不对外报告是哪几页，调用方无从得知结果少了内容。
- 处理：术语改为先按板块 `术语与说明` 送抽取（`_chunk_section_blocks` 分批），没有该标题才退回最后两页兜底；提示词构建时记录 `covered` / `truncated` 两个页集合，抽完写进 `report_meta.pages_truncated` / `missing_pages`，并生成两条用户可读的识别提示（结果页与导出 PDF 都显示）。
- 预防：**凡“按条件挑页送模型”的分支，都要同时输出覆盖页清单**，不允许只改“送什么”不改“告诉用户送了什么”；已变成测试用例（截断告警 2 条 + 术语页夹在中间 1 条），并做反向验证（把 `_apply_coverage` 换成空实现，3 条用例变红）。
- 版本节点：v0.3.13。

### P85 支付验收脚本依赖 Redis 里的 IP 日限计数，跑几次就整片变红
- 现象：做拦截类反向验证时反复执行 `verify_billing.php`，第三次之后从「短信发送与验证码校验」开始连锁失败，报「当前网络今日验证码次数已达上限」，14 项只剩 4 项通过；期间业务代码一次没改。
- 原因：短信日限计数在 Redis（`credit_sms:dayip:{day}:{ip}`），脚本固定用 `127.0.0.1` 发短信，30 条/IP/天 的额度被自己反复跑吃掉；脚本开跑前只清了数据库的 `credit_recognition_sms_log`（按 uid），没清 Redis 计数，所以“清过库”给人一种可以重复跑的错觉。
- 处理：脚本开跑前连带清 `Cache::delete('credit_sms:dayip:' . date('Ymd') . ':127.0.0.1')`；连跑两次都是 14/14。
- 预防：验收脚本的“可重复”要按**它实际依赖的全部状态**清（数据库 + 缓存 + 文件），不能只清库；改过验收脚本后“连跑两次”固定成动作，写进 `验证记录.md`（S171）。

### P84 自定义隐私弹窗在真实链路里永远轮不到（微信在登录页就先弹了）
- 现象：真机上换一个从未授权过的微信号扫码，进「商城登录」页就弹出隐私授权框，但弹的是**微信官方样式**（顶部“资料识别小工具 小程序提供服务”气泡、正文“隐私政策概要”、底部“同意并继续/取消”），不是我们自己写的那套「服务与隐私协议」。等登录完成进到上传页，那行自检显示「已授权」，点选文件不再弹任何框。
- 原因：CRMEB 的「授权登录」本身就会调用隐私接口，微信在这一步就要求授权；而我们的 `wx.onNeedPrivacyAuthorization` 只注册在 `pages-modules/credit_recognition/index.vue` 的 `onLoad` 里，登录页没人接住，微信按官方规则**兜底展示自己的弹窗**。用户同意后授权状态已持久化，走到上传页自然不再要求授权 —— 也就是说上传页那套自定义弹窗在真实链路上没有生效机会，只有开发环境的「模拟隐私拦截」按钮能触发。
- 处理：判定为**实现选型错误**而非缺陷。改用微信官方隐私弹窗（合规能力由平台提供，自带指引链接与同意/取消），删除自定义弹窗与模拟按钮；同时在上传页提供「查看《用户隐私保护指引》」入口（`wx.openPrivacyContract`），满足“小程序内应有隐私政策显著入口”的要求。
- 预防：写进规格与复盘记录——**注册隐私监听必须放在应用启动时（`App.vue` 的 `onLaunch`）并配一个全局弹窗组件**，否则任何早于该页面的隐私调用都会让自定义弹窗变成死代码；判断“隐私弹窗是否生效”不能只看模拟按钮，要看真机首次进入时弹的是谁的框。
- 版本节点：v0.3.11（待提交）。

### P83 换号扫码报「暂无体验权限」，页面完全打不开
- 现象：把第二个微信号加为后台成员（开发者已勾），扫开发者工具生成的预览码，手机上只有一页「错误 / 暂无体验权限」，任何页面都打不开。
- 原因：**项目 manifest 里的 `mp-weixin.appid` 与后台小程序的真实 AppID 不是同一个**。源码写的是 `wx981b086f407a0b19`，后台「设置 → 基本设置」实际是 `wx268d24026b15198d`。预览码打开的是 `wx981b` 那个小程序的开发版，而成员是加在 `wx268d` 下的，两个小程序成员列表不通用，所以微信直接判无权限。另外 `app-plus` 里还残留第三个 appid `wx277a269f3d736d67`（App 端登录/分享用），三处各不相同，排查时容易被带偏。
- 处理：把 `src/manifest.json` 的 `mp-weixin.appid` 改为后台真实值 `wx268d24026b15198d`，重新编译并核对 `dist/dev/mp-weixin/project.config.json` 一致；README/WORK 里的 appid 记录同步更新。
- 预防：写进 README 的“最容易坏”——**换项目或换小程序时，先比对源码 appid、编译产物 appid、后台 AppID 三者是否一致**；再遇到“暂无体验权限”，第一步就看 appid 而不是成员权限。
- 版本节点：v0.3.11（待提交）。

### P82 H5“载入示例报告”点了没反应
- 现象：H5 上传页点“载入示例报告（开发用）”，网络面板里 `credit_sample.pdf` 显示 network error，页面没有任何文件被选中。
- 原因：示例 PDF 放在壳的静态目录，经 8011 提供；H5 页面在 8080，`uni.downloadFile` 在浏览器里是 XHR，静态文件没有 CORS 头，被浏览器直接拦掉（接口 `/api/*` 有 CORS 头，所以登录是好的）。
- 处理：把示例 PDF 复制到 `src/static/`，H5 分支用同源 `/static/credit_sample.pdf`，小程序分支仍用 `HTTP_REQUEST_URL + '/credit_sample.pdf'`（条件编译区分）；实测同源 200、页面显示示例文件名。
- 预防：写进测试用例（构建产物检查条件编译分支）；新增“仅开发用”的静态依赖时，先确认跨源与 CORS，而不是只看接口能不能通。
- 版本节点：v0.3.10。

### P81 H5 直达结果页被重定向到首页
- 现象：浏览器直接打开 `/pages-modules/credit_recognition/result?job_id=xxx`，被重定向首页，控制台报 `No match found for location`。
- 原因：页面注册路径是 `result/index`，H5 是 history 路由，少写 `/index` 就没有对应路由；页面内部的 `routes.result` 是写全的，所以只有“手输/粘贴链接”才会踩到。
- 处理：验证与文档里的直达链接统一写全 `result/index`。
- 预防：写进验证记录的备注与 README 的演示路径说明；H5 链接一律从 `routes.js` 复制，不手写。
- 版本节点：v0.3.10。

### P80 导出 PDF 一直只有 1 页摘要
- 现象：结果页明细齐全，导出文件只有核心字段 + 风险解读 + 免责声明，且明细页码无处可查。
- 原因：`export_pdf(job_id, fields, risk)` 只接收核心字段；`summary.report`（10 个板块）与 `warnings` 根本没传进来，属于接口设计遗漏而不是渲染问题。
- 处理：路由改为把 `summary.get("report")` 与 `summary.get("warnings")` 一并传入；`export_pdf` 增加“报告明细”大节，逐板块、逐条带页码输出；先写 `tests/test_export_pdf.py` 看红（5 条失败）再实现。
- 预防：写进测试用例（7 条导出用例，含“空明细也能导出”）；新接口设计时先列“调用方要用的数据是否都在入参里”。
- 版本节点：v0.3.9。

### P79 两个服务的 PII 打码口径不一致
- 现象：聊天侧 `deepagent-backend/pii.py` 会打码 16–19 位卡号，中台 `app/logging_setup.py` 只打码证件号与手机号；导出 PDF 若直接用中台的 `mask_text`，卡号会原样落进文件。
- 原因：两处各写一份正则，第 5 轮只在聊天侧补了卡号规则，中台没同步。
- 处理：中台 `mask_text` 增加 `(?<![\d*])(\d{4})(\d{8,11})(\d{4})(?!\d)` 规则（前 4 后 4），并在 `_Writer.line` 这个唯一文字出口统一调用，而不是逐字段判断；补 `test_mask_bank_card_numbers`（含“已打码不再重复处理”）。
- 预防：打码只在一处出口做；金额、日期、25 位报告编号有专门断言，避免误打码。
- 版本节点：v0.3.9。

### P78 文档把“无权限返回 403”写成了确定值
- 现象：`docs/权限矩阵.md` 里管理端“无权限管理员”一列写的是 403，实测直调三个接口全是 `status:400` + `msg:暂无权限`。
- 原因：上一轮只验证了“菜单不可见”，403 是想当然的通用约定，没有实测就写成了结论。
- 处理：按实测改文档（400 / 暂无权限，`AuthException` 无 code 时全局按 `code ?: 400` 返回）；新增 `scripts/verify_admin_permission.php` 自建无权限角色与临时账号复跑，5/5 通过并自动清理。
- 预防：写进规则——文档里的状态码、返回值只有跑过才能写确定值，没跑过标“待补”；权限类结论必须给可复跑脚本。
- 版本节点：v0.3.9。

### P77 改完中台代码不重启，导出仍是旧格式
- 现象：`app/risk.py` 改完、单测全绿，从真实服务导出的 PDF 仍是 1 页旧版，证件号也没打码。
- 原因：8021 的 uvicorn 是驻留进程，没有 `--reload`，Python 已加载的模块不会自动更新。
- 处理：重启 8021 后复验通过（2 页、含明细与页脚、证件号打码）。
- 预防：写进 WORK.md 启动命令旁（已有一句“改完代码必须重启”），本轮补一句“导出格式类改动必须重启后点验一次”；单测绿不等于线上生效。
- 版本节点：v0.3.9。

## 第 11 轮外部依赖适配层

### P76 演示构建临时关闭微信隐私强校验
- 现象：隐私指引提交后仍在审核，真机选文件持续报 `chooseMessageFile:fail api scope is not declared`；主动调 `wx.requirePrivacyAuthorize` 也不弹窗。
- 原因：`__usePrivacyCheck__: true` 时需要开发者自己监听 `wx.onNeedPrivacyAuthorization` 并实现同意按钮；项目未实现，且指引未审核通过时官方弹窗也不可用。
- 处理：演示构建把 `__usePrivacyCheck__` 设为 `false` 绕过；代码保留 `getPrivacySetting` + `requirePrivacyAuthorize` 调用，待正式实现弹窗。
- 预防：写进欠债 #41 与 README；发布检查清单增加“隐私开关必须为 true、弹窗有回归用例”。
- 版本节点：v0.3.8（收尾）；**v0.3.9 已解决**——指引审核通过，`__usePrivacyCheck__` 改回 `true`，上传页实现 `wx.onNeedPrivacyAuthorization` + 自定义弹窗，构建产物含同意按钮（欠债 #41 结清）。**后续（v0.3.11）**：自绘弹窗真机不生效，已改为微信官方弹窗，见 P84。

### P75 关闭最小化窗口后后端全挂
- 现象：双击启动脚本后关掉任务栏里的最小化窗口，8011 全部 502；从工具会话里拉起的进程也在会话结束后被回收。
- 原因：php-cgi 是控制台进程，窗口关闭即退出；工具会话启动的子进程随会话结束被回收。
- 处理：修复 `tools/start-backend.bat`（清空 `NGINX` 环境变量、英文注释、同时拉起 8021）；新增 `tools/start-backend.ps1` 与 `tools/run-services-hidden.ps1`，需要无窗口时用 WMI 分离启动。
- 预防：写进 README“窗口不能关”；巡检发现 502 先查 9000–9003 与 8021，而不是先查业务代码。
- 版本节点：v0.3.8（收尾）。

### P74 轮次文档缺第 10 轮且排序错乱
- 现象：`docs/` 只有第 1–9、11 轮文件，第 10 轮只存在于 `WORK.md` 状态；文件名按字符串排序时第 11 轮排在第 1 轮前面。
- 原因：文件名没有补零，且轮次文档没有统一索引与命名约定。
- 处理：全部改为两位数前缀（`第01轮`–`第11轮`）；补 `docs/第10轮规格.md`；同步 README、WORK、spec、验证记录里的引用。
- 预防：写进规则——新增轮次文档一律用 `第NN轮` 命名，收尾时检查所有引用可解析。
- 版本节点：v0.3.8（收尾）。

### P73 开发者工具模拟器整体点不动
- 现象：连续热编译后，模拟器内所有页面点击无响应，只有开发者工具自身工具栏可用。
- 原因：模拟器/页面框架假死，运行日志只有 `appservice webview loadstop`，无 JS 异常；与页面事件代码无关。
- 处理：完全退出开发者工具（含托盘进程）后重开，恢复可点击。
- 预防：写进规则——模拟器整体无响应时先重启工具，不要改业务代码；只有单页无响应才查事件逻辑。
- 版本节点：v0.3.8（收尾）。

### P72 真机选文件报 `api scope is not declared`
- 现象：手机预览版点“选择 PDF 文件”，返回 `chooseMessageFile:fail api scope is not declared`，模拟器正常。
- 原因：`chooseMessageFile` 属于微信隐私接口，小程序后台《用户隐私保护指引》未声明“选择文件”；开发者工具不校验该声明。
- 处理：演示阶段改用“载入示例报告（开发用）”完成真机链路验证；正式使用需在公众平台补齐隐私声明后重试。
- 预防：写进 README 与优化表 #40，真机验收前先检查隐私声明，而不是先怀疑代码。
- 版本节点：v0.3.8（收尾）；v0.3.9 补齐隐私声明与弹窗后该报错前提已消除；**v0.3.11 真机确认授权由微信官方弹窗接管（见 P84）**。

### P71 开发辅助代码含硬编码测试口令
- 现象：为绕过测试号登录，曾在 `App.vue` 启动逻辑里写入 `13000000000 / Test123456` 自动登录。
- 原因：调试期为了少点几步，把临时口令写进了源码。
- 处理：真机验证完成后整段删除；登录改走授权页新增的“账号登录”入口。
- 预防：写进规则——口令、令牌不进源码；调试辅助代码在收尾前必须删除或改为本地未入库配置。
- 版本节点：v0.3.8（收尾）。

### P70 文档与实现不一致：benchmark 退出码写成“只看关键字段”
- 现象：`benchmark.py` 文件头写“关键字段不一致才退出 1”，实际任意字段不符即退出 1；`WORK.md` 第 55 行同样写成只看关键字段。审计时还误判“仓库只有 1 个内联样本”，实际 `recognition-api/evaluation/benchmark.json` 已入库 3 份基准（真实样本仅本地）。
- 原因：评测脚本从“关键字段”扩到“任意字段 + 状态/明细条数”后，注释与文档没有同步；审计只看了 `middle-platform/evaluation/`，漏看 `recognition-api/evaluation/`。
- 处理：两处说法改为“任意字段不一致或状态不是 ok 时退出 1”，并注明 `run_benchmark.py` 还会比对页数、`mode`、明细条数；文档写清 3 份基准的入库范围。
- 预防：写进规则——改判定范围时同一次提交同步注释与文档；验收数字必须写清可复现命令与样本来源，审计先确认目录全貌再下结论。
- 版本节点：v0.3.8（收尾）。

### P69 对象存储改造容易波及上传/流水线/留存
- 现象：PDF 路径在 `jobs.stored_path`、流水线、留存、删除接口四处使用，直接换成 MinIO 容易漏改。
- 原因：原实现默认 `stored_path` 是本地绝对路径，没有存储抽象。
- 处理：新增 `app/storage.py`，`jobs.stored_path` 改存 `local:`/`minio:` 引用；Local 兼容旧绝对路径；上传、流水线、留存、删除、`/health` 全走 `StorageProvider`。
- 预防：加进测试用例——Local 往返/越界/旧路径、MinIO Fake 客户端、缺配置校验共 5 条；全量 pytest 110 passed。
- 版本节点：v0.3.7。

### P68 回调防重放测试一开始测成了“坏签名”
- 现象：同一 nonce 换报文的重放用例先因签名不对被拒，测不到 nonce 分支。
- 原因：篡改报文后没有用同一 nonce 重新签名。
- 处理：用同一时间戳和 nonce 对篡改报文重新签名，确保进入 nonce 校验，再断言 `NONCE_REPLAY`。
- 预防：加进测试用例——`verify_billing.php` 的“nonce 重放不同报文返回 401”固定该做法。
- 版本节点：v0.3.7。

### P67 真实支付不是代码问题，是资质与成本问题（选 mock 的依据）
- 现象：本项目若接真实微信支付，需要企业/个体户主体、商户号、API v3 密钥、证书、备案 HTTPS 回调域名与年费。
- 原因：个人主体无法开通微信支付，真实密钥也不适合展示；短信同样要签名报备和按条计费。
- 处理：支付/短信做 `PaymentProvider` / `SmsProvider` 适配层，mock 走真 HMAC 签名、真状态机、真幂等；真实实现保留配置校验与算法。
- 预防：写进规则与文档——演示项目不接真实商户号；`PAY_DRIVER=wechat` 缺配置启动即报错，避免“假装上线”。
- 版本节点：v0.3.7。

## 第 10 轮质量线

### P66 Deep Agent 单轮 prompt tokens 偏高（7568）
- 现象：一句“只回复 OK”消耗 7568 input tokens，主要花在抽取长提示词和 Deep Agents 默认文件/子 Agent 工具上。
- 原因：问答 Agent 加载了给抽取用的 9k 字符提示词，同时保留了 `ls/read_file/task` 等 8 个内置工具和默认通用子 Agent。
- 处理：改用 721 字符问答专用提示词；用 `HarnessProfile(excluded_tools=..., general_purpose_subagent=enabled=False)` 只保留 6 个业务工具。单轮降到 1236 tokens。
- 预防：加进测试用例——`tests/test_prompt_budget.py` 限制系统提示 ≤1200 字符并校验 6 个业务工具仍在。
- 版本节点：v0.3.6。

### P65 OCR 逐行置信度没有落库，复核时看不到哪一行不可靠
- 现象：`pages` 只存整页文本，百度 `probability` 和 RapidOCR `score` 在排版后丢失。
- 原因：OCR 适配层统一返回 `{页码: 文本}`，逐行明细没有进数据库，也没有查询入口。
- 处理：新增 `OCRPageResult/OCRLine` 与 `ocr_lines` 表；百度取 `probability.average`、本地取 `score`，坐标一并保存；`/v1/reports/{id}/blocks` 增加 `ocr_lines` 字段（文本打码）。
- 预防：加进测试用例——模拟百度响应、RapidOCR 输出与带置信度的 provider 各一条，覆盖落库、接口返回和旧 provider 降级。
- 版本节点：v0.3.6。

## 第 9 轮 A 线补丁

### P64 评估样本目录被 `.gitignore` 的 `data/` 吞掉
- 现象：`evaluation/data/*.pdf` 放好后 `git status` 看不到，提交会漏样本。
- 原因：`recognition-api/.gitignore` 的 `data/` 匹配任意层级的 data 目录。
- 处理：样本目录改名 `evaluation/fixtures/`，`benchmark.json` 改用相对路径，重跑 3/3 PASS。
- 预防：变成自动检查——提交前跑 `git status --untracked-files=all`，新增样本目录不叫 `data`。
- 版本节点：v0.3.5。

### P63 告警 webhook 只发通用 `{"text"}`，飞书/企微机器人不认
- 现象：巡检失败能退出 1，但飞书/企业微信自定义机器人收不到消息或报参数错误。
- 原因：两类机器人要求不同 JSON 结构，原先统一发 `{"text": "..."}`。
- 处理：按 webhook host 自动适配（`feishu.cn|larksuite.com` → `msg_type/content.text`；`qyapi.weixin.qq.com` → `msgtype/text.content`；其他保持通用），body 用 UTF-8 字节发送。
- 预防：加进测试用例——本地监听器 + 关闭端口制造失败，三种 URL 形态各跑一次并核对 body 与退出码。
- 版本节点：v0.3.5。

## 第 9 轮：真实报告脱敏验证

### P62 巡检脚本把 Redis ping 的 true 当成失败
- 现象：`ops-check.ps1` 的 Redis 项始终 FAIL，实际输出是 `1`。
- 原因：phpredis 6 的 `ping()` 返回 bool true，直接 `echo` 输出 `1`；巡检脚本按 `PONG` 字符串比较。
- 处理：`tools/redis_ping.php` 统一把 true/PONG/+PONG 归一化输出 `PONG`。
- 预防：巡检探针只输出固定机器可读值（如 `PONG`/`ok`），不在巡检侧兼容多种返回形态。
- 版本节点：v0.3.4。

### P61 PowerShell 5.1 读 UTF-8 无 BOM 脚本报语法错误
- 现象：首版 `ops-check.ps1` 含中文注释与提示，执行报 `Unexpected token ')'` 和乱码。
- 原因：Windows PowerShell 5.1 按系统 ANSI（GBK）读取无 BOM 的 UTF-8 脚本，多字节中文被截断，引号配对失败。
- 处理：`tools` 下计划任务脚本统一改为纯 ASCII（注释与输出英文）。
- 预防：交付前用 `powershell -NoProfile -File` 实跑一次；需要中文时保存为 UTF-8 with BOM 或改用 pwsh 7。
- 版本节点：v0.3.4。

### P60 手写 Redis 写验证码持续 NOAUTH
- 现象：H5 复测准备脚本直接 `new Redis()` 写 `code_13000000000`，读取 `.env` 密码为空，连续 NOAUTH。
- 原因：`.env` 是 `[REDIS]` 分段加大写键，自写解析器与 ThinkPHP `env()` 规则不一致；缓存键还有 tag/前缀，不能手拼。
- 处理：改为引导框架调用 `CacheService::set/get` 写验证码，写入后立即回读校验。
- 预防：涉及框架缓存一律走框架 API；运维脚本写完必须回读验证，不直接操作 Redis 键。
- 版本节点：v0.3.4。

### P59 扫描件 OCR 后表格被拆散，抽取结果为空
- 现象：脱敏扫描件 3 页全部走百度 OCR（`accurate_basic`），识别 1,625 字，但抽取全为 0、字段全 missing。
- 原因：基础版接口不返回坐标，表格单元格被拆成一行一个值；模型无法还原行列关系。
- 处理：改用 `accurate`（高精度含位置版），按坐标把同一行的单元格合并（间距大用 `|`，小用空格）；复测 4 条明细、4 条查询，字段状态与文字版一致。
- 预防：OCR 验收同时看“字数、行数、抽取条数”；换 OCR 版本时先跑一份表格样本对比行数。
- 版本节点：v0.3.3（已修）。

### P58 真实报告姓名行带冒号，首版脱敏漏打码
- 现象：真实报告的姓名行为“姓名：XXX”，首版脱敏正则只匹配“姓名XXX”，姓名未打码；抽取结果把真名回填进 `personal_info.name`。
- 原因：正则未处理冒号/空格；校验只比对了“已识别值”，没有检查标签行剩余文本。
- 处理：改为按“标签[:：]值”解析，姓名跨页反查；校验同时要求“原值残留 0 + 姓名行残留 0”；发现后立即删除任务、上传文件、报告和索引。
- 预防：落地 `tools/mask_credit_report.py`；真实报告必须先本地脱敏、校验通过再进链路；不得把真实报告送百度 OCR 除非另行授权。
- 版本节点：v0.3.1。

## 第 8 轮：欠债清理

### P57 每页落块后担保/追偿记录重复
- 现象：改为每页一块后，同一任务担保 8 条、追偿 4 条，比基线翻倍。
- 原因：分批边界让同一条记录的 `open_date` 只在一批出现；旧签名含开户日期，两批签名不同，去重失效。
- 处理：担保签名改为责任人类型、机构、业务类型、责任金额、余额；追偿按机构、业务类型、原债权人、金额、接收日期（字段名关键词识别）。
- 预防：跨批去重只用两批都稳定的字段；新增字段先跑一次真实任务看条数。
- 版本节点：v0.3.0。

### P56 板块跨页导致页码错位、单块超限
- 现象：明细块从第 4 页跨到第 11 页，提示里整块都标成第 4 页；10k 字板块无法按批切小。
- 原因：`split_sections` 只在标题变化时落块，跨页内容并成一个块。
- 处理：每页结束即落块；单页仍超上限时按行再切，页码保持不变。
- 预防：凡是带页码的上下文，块边界不得跨页；用单测锁定“每页一块”。
- 版本节点：v0.3.0。

### P55 注册开机任务被拒绝
- 现象：`schtasks /Create` 和 `Register-ScheduledTask` 均报 Access denied / 参数被空格截断。
- 原因：注册计划任务需要管理员权限；路径含空格时 `/TR` 引号解析也不稳定。
- 处理：改用当前用户的启动文件夹 `.cmd`，调用 `tools/start-redis.ps1`；脚本从 `.env` 读密码且幂等。
- 预防：无管理员权限时优先用启动文件夹；脚本不硬编码密码。
- 版本节点：v0.3.0。

## 第 7 轮：抽取分批

### P54 启动脚本里的 NGINX 变量让 nginx 起不来
- 现象：`tools\start-backend.bat` 提示 started，但 8011 不监听；`error.log` 报 `invalid socket number ... in NGINX environment variable`。
- 原因：脚本 `set "NGINX=...nginx.exe"`，nginx 会把名为 `NGINX` 的环境变量当成继承套接字列表。
- 处理：变量改名为 `NGINX_EXE`，启动参数同步替换。
- 预防：启动脚本不要使用与程序保留变量同名的环境变量。
- 版本节点：v0.2.9。

### P53 本地后端进程随旧任务一起退出
- 现象：停掉 8021 旧进程后，8011（nginx + php-cgi）也消失，浏览器全链路复测所有接口 network error。
- 原因：8011 与旧任务由同一后台会话启动，进程树被一并清理；直接 `Start-Process` 起的子进程会在命令结束时被回收。
- 处理：用后台任务方式重新启动 4 个 php-cgi（9000–9003）与 nginx（8011），`/api/basic_config` 恢复 200。
- 预防：重启中台前先确认壳后端独立运行；长时间联调时壳后端用独立后台任务，不挂在临时命令下。
- 版本节点：v0.2.9。

### P52 代码已改但 8021 仍跑旧逻辑
- 现象：全新上传只调用一次模型（usage 16,494/7,269），结果术语 17、`overdue_amount=54625`，与分批后的预期不符。
- 原因：8021 的 uvicorn 进程在改动前启动，未加 `--reload`，Python 模块仍是旧代码。
- 处理：停止旧进程，用 `middle-platform\recognition-api\.venv\Scripts\python.exe -m uvicorn app.main:app` 重启，复测 6 批、`overdue_amount=106084`。
- 预防：改完中台代码必须重启 8021 再验收；真实上传复测要核对 usage 是否出现多批调用。
- 版本节点：v0.2.9。

### P51 单次抽取 completion 撞 8192
- 现象：加完担保分类规则后，真实任务出现 `finish_reason=length`，随后 `模型输出不是合法 JSON`。
- 原因：单次调用 completion 约 7,846，接近 8,192 上限，规则一多就截断。
- 处理：大报告改为 6 批（头部、明细、担保/追偿、公共/查询、声明、术语），每批只允许输出指定顶层键。
- 预防：单批 completion 持续记录；超过 6,000 就提前拆批，不等报错。
- 版本节点：v0.2.8。

### P50 分批后担保/追偿记录翻倍
- 现象：同一任务担保 4→6/8，追偿 2→3/4，勾稽警告“担保笔数不一致”。
- 原因：两个批次对同一条记录用了不同别名字段（`claim_amount` / `debt_amount`、`claim_receipt_date` / `claim_receive_date`），整对象签名不同，去重失效。
- 处理：担保按责任人类型、机构、业务类型、开户日期、责任金额签名；追偿按机构、业务类型、原债权人、金额、接收日期签名，日期/金额按字段名关键词识别。
- 预防：跨批明细去重必须用业务键，不用整对象 JSON；新增字段别名时补一条去重用例。
- 版本节点：v0.2.8。

### P49 分批后声明从 3 条掉到 1 条、页码错
- 现象：`declarations` 只剩 1 条；补充分批后条数对了，但页码全是板块起始页。
- 原因：“本人声明/异议标注”是账户表格里的单元格，按板块切分落不到“声明与异议”板块；片段页码取的是板块起始页。
- 处理：全页扫描关键词抓 7 行片段；`page` 直接用真实页；报告末尾“报告说明/编制说明”遇到即停止，避免把名词解释当声明。
- 预防：单元格型板块不依赖标题识别；声明类数据必须有页码用例。
- 版本节点：v0.2.8。

### P48 分批后术语表 85 条
- 现象：同一符号按账户类型重复输出，术语表膨胀到 85 条。
- 原因：提示词要求区分账户类型，模型把共用的“非循环贷/循环贷一/循环贷二”说明拆成三份。
- 处理：glossary 每个符号只输出一条，`term` 只写符号；合并时按 `term` 去重。
- 预防：术语表以“符号唯一”为准；新增提示词规则时先用真实任务看条数。
- 版本节点：v0.2.8。


## 第 4 轮开工前已知问题

### P47 Redis 重启后本地 token 全部失效
- 现象：重启 WSL Redis 后，壳接口返回 401，健康检查期间还出现 503。
- 原因：登录态存在 Redis；重启后 token 与验证码缓存清空。
- 处理：重新走 `/api/login/mobile` 登录；验证码按真实前缀 `cache_6b16ed5f05a8d:code_<phone>` 写入。
- 预防：本地测试脚本先登录再跑接口，不假设 token 长期有效；Redis 重启后先做一次登录冒烟。
- 版本节点：v0.2.7。

### P46 小程序仍调用 H5 专用导出函数
- 现象：小程序编译产物里同时出现 `exportCreditPdf` 与 `downloadFile`，H5 专用请求先执行，失败时不会走小程序下载。
- 原因：`const buffer = await exportCreditPdf(...)` 写在 `#ifdef H5` 条件块之外。
- 处理：把调用与 Blob 使用一起放进 `#ifdef H5`；小程序改走 `uni.downloadFile + uni.openDocument`。
- 预防：条件编译检查时，H5-only API 的调用与使用必须成对放在同一个 `#ifdef H5` 内。
- 版本节点：v0.2.7。

### P45 菜单脚本写入生成列报 3105
- 现象：`install_menu.php` 插入菜单时报 `The value specified for generated column 'menu_key_unique' ... is not allowed`。
- 原因：`eb_system_menus.menu_key_unique` 是数据库生成列，不能显式赋值。
- 处理：插入与更新时排除 `menu_key_unique`，由数据库自动生成。
- 预防：写菜单迁移前先 `SHOW COLUMNS`，过滤 `Extra` 含 `GENERATED` 的列。
- 版本节点：v0.2.6。

### P44 复核列表报 Model clone 异常
- 现象：`GET /adminapi/credit/review/jobs` 返回 400，日志指向 `think-orm/Model.php:881`，`Class "think\InvalidArgumentException" not found`。
- 原因：DAO 对 `$this->getDb()` 返回的 Model 实例做 `clone` 统计总数，ThinkORM 明确禁止 clone Model。
- 处理：改用 `Db::name('credit_recognition_job')` 查询构造器，条件和 clone 都落在 Query 上。
- 预防：DAO 分页统计统一用 Query，禁止 clone Model。
- 版本节点：v0.2.6。

### P42 报告不可删除、失败文件不可重试
- 现象：用户无法主动删除报告；同一失败文件再次上传仍返回原失败任务。
- 原因：中台没有 `DELETE /v1/reports/{job_id}`；`find_by_hash` 不区分任务状态。
- 处理：已完成（v0.2.5）：新增 `DELETE /v1/reports/{job_id}`；同哈希 `failed` 任务清空旧产物、重置 `queued` 并重跑；单测覆盖越权、处理中、审计与文件清理。
- 预防：删除与重试都要有单测；删除后 `GET /v1/jobs/{id}` 必须 404。
- 版本节点：v0.2.5。

### P41 无导出与风险解读
- 现象：结果页只有字段，不能下载 PDF，也没有风险结论。
- 原因：中台没有导出接口，报告响应不含解读。
- 处理：已完成（v0.2.5）：报告响应加 `risk`，新增 `/export.pdf`（规则解读 + 核心字段 + 免责声明，PyMuPDF `china-s` 中文字体）。
- 预防：风险规则逐条用例；PDF 校验 `%PDF-` 文件头与中文字体。
- 版本节点：v0.2.5。

### P43 停旧中台进程后任务索引文件消失
- 现象：重启 8021 后 `data/index/j_fca9b609107d422b.faiss` 不存在，检索会降级为 BM25。
- 原因：未定位；停进程时文件被系统回收（沙箱记录显示进入回收站）。
- 处理：用 `python scripts/backfill_units.py --job-id j_fca9b609107d422b` 重建索引，输出 `units_ok`。
- 预防：重启中台后检查 `data/index`，缺失即回填；生产环境把索引目录放到独立持久卷。
- 版本节点：v0.2.5。

### P40 聊天 PII 已解决，真实报告 OCR 授权未解决
- 现象：Agent 对话曾展示完整证件号/手机号；真实报告送百度 OCR 尚未授权。
- 原因：历史遗留。
- 处理：聊天 PII 已在 v0.2.6 解决（工具输出统一打码证件号/手机号/卡号，6 条单测）；真实报告 OCR 仍需明确授权，当前只用合成/公开样本。
- 预防：上线检查单里保留 OCR 授权为阻断项，未完成不得接真实用户。
- 版本节点：PII v0.2.6；OCR 授权待定。

## 壳接中台（第 3 轮）

### P39 新增 H5 分包在运行中的 dev server 不生效
- 现象：访问新页面时 URL 一闪后回到首页；Vite 日志报 `Failed to resolve import "./pages-modules/credit_recognition/index.vue"`。
- 原因：dev server 先读到模块 `pages.json` 片段、页面文件当时还没落盘，生成的 `pages-json-js` 缓存了失败导入；运行中的 dev server 也不会重新合并新增分包。
- 处理：确认 `pages.json` 与页面文件同时存在后重启 H5 dev server；日志出现 `[uni-auto-subpackages] 已注入模块分包：pages-modules/credit_recognition(2页)` 即正常。
- 预防：新增分包先落页面再写片段，或一次性写完并重启；验收必须同时看 dev server 注入日志与页面 URL。
- 版本节点：v0.2.4。

### P38 H5 路由是 history 模式，`#` 路径不生效
- 现象：用 `/#/pages-modules/credit_recognition/index` 打开新页面，URL 一闪后回首页，控制台无报错。
- 原因：`manifest.json` 的 `h5.router.mode` 为 `history`，哈希路径不被识别。
- 处理：改为 `/pages-modules/credit_recognition/index` 后正常。
- 预防：H5 路由验收前先读 `manifest.json` 的 `h5.router.mode`，不要默认 hash。
- 版本节点：v0.2.4。

### P37 同一失败文件无法重试
- 现象：失败任务用同一份文件再上传，仍返回原失败任务，页面无法重新识别。
- 原因：中台按文件哈希幂等（`find_by_hash` 不区分状态），壳侧也复用同一记录；本轮未做删除/重跑接口。
- 处理：换文件可正常重试；已记入欠债表 #16。
- 预防：下一轮补 `DELETE /v1/reports/{job_id}` 或任务重跑接口，壳侧失败重试走新任务。
- 版本节点：v0.2.4。

## 中台 recognition-api

### P36 UI 流式输出时整页卡死（Chrome 报“此页面没有响应”）
- 现象：在 UI 里提问后输入框一直显示 `Running...`，随后 Chrome 弹出“此页面没有响应 / 等待 / 退出页面”，页面主线程被占满；后端日志显示 run 已正常结束。
- 原因：`useChat` 直接把 `stream.messages` 交给渲染，每来一个 token 就重算整段对话并把正在生成的消息整段 Markdown 重新解析；长回答（实测一条 18,885 字）时代价随长度平方增长，主线程饱和。长会话（23,205 字提问 + 18,885 字回答）叠加后更明显。
- 处理：`useChat.ts` 对流式消息做节流——流式中每 150ms 采样一次渲染，`isLoading` 结束后立即对齐最终消息；其余逻辑（提交、停止、interrupt）不变。
- 预防：大文本流式渲染必须节流或分段；验收用例要包含“上万字回答 + 长会话历史”，不能只测两句短问答。
- 版本节点：未提交。

### P35 向量抽取链路不落核心字段、复用索引时会漏抽明细
- 现象：`mode=rag` 任务的 `summary.report` 数据完整，但 `fields` 表 10 个核心字段全是 `value=NULL / status=missing / confidence=0.0 / page=NULL`；用 `reprocess_job.py` 复用已有任务重跑时，信贷账户从 15 条掉到 9 条，勾稽告警“信贷账户数 15 与明细条数 9 不一致”。
- 原因：
  1. `extract_report_from_context` 的提示词只写“按 Schema 2.2 抽取”，没有像全文链路那样要求输出 `field_evidence`，`validate_fields` 收到空证据，10 项全部判 missing——字段落库链路的故障，不是 OCR/识别不准。
  2. `rag_extract.build_context` 用检索结果的 `parent_text` 拼上下文，而结构化单元的父块是它自己；索引里已有旧报告的结构化单元时，某页会先命中短句单元，整页原文被 `setdefault` 挤掉，模型看不到该页账户。
  3. `vector_store.add()` 在 `reset()` 后仍尝试 `read_index`，每次重建都打一条“索引读取失败”告警，掩盖真实问题。
- 处理：
  1. `extract.py` 抽出 `SCHEMA_RULE / EVIDENCE_RULE / DETAIL_RULE` 三份共用规则，全文与向量两条链路都要求输出 10 个 `field_evidence`（找不到也要给 `value=null`），并补上 `overdue_periods` 取值规则与币种保留规则。
  2. `build_context` 一律用 `pages` 表的整页原文拼上下文，结构化单元只作检索入口，不再覆盖页面文本。
  3. `add()` 仅在索引文件存在时才读取旧索引，重建时直接新建。
  4. 新增 `scripts/reprocess_job.py`：提示词或 Schema 变更后按向量库重跑已有任务，不必重新上传 PDF。
- 预防：提示词/链路改动后必须同时断言“`fields` 10 项非空”和“明细条数 = 概要条数”，只验证报告 JSON 不算通过；上下文拼装只允许用整页原文，工具目录变更要跑 `pytest` 并核对 `chunks` 数。已落成 S65 用例与 `reprocess_job.py` 回归入口。
- 版本节点：未提交。

### P34 按板块 top-k 检索导致明细被截断
- 现象：改成“向量库检索后抽取”的第一版，15 页样本只抽出 6 个信贷账户、2 条担保，术语只剩 4 条。
- 原因：每个板块只取 top-4 块，信贷明细横跨 10 多页、每页多块，排名靠后的账户页被截掉。
- 处理：`rag_extract.build_context` 改为按该任务块总数检索（`top_k = chunks 总数`），按页码去重后拼上下文（上限 6 万字），仍全部经 FAISS/BM25 检索得到；重跑后恢复 15/2/4/10/12/5/17。`mode=rag` 落库，索引不可用自动回退全文。
- 预防：检索式抽取不能按“每板块固定 top-k”覆盖长表格；按文档规模调整召回量，并用“明细条数 vs 概要”勾稽做回归断言。
- 版本节点：未提交。

### P33 Agent 递归 100 次、界面一直转圈
- 现象：UI 提问后一直跑，最终报 `GraphRecursionError: Recursion limit of 100 reached`；日志里 `/v1/search` 连续 20+ 次 `422`。
- 原因：模型给 `search_report` 传了超出接口范围的 `top_k`（接口限制 1–20）或空 query，中台返回 422；Agent 把错误当可重试，反复调用直到递归上限。
- 处理：在 `agent.py` 两个检索工具入口夹紧参数（`top_k` 夹到 1–20 / 1–10，query 去空并截到 200 字），不让非法值到达中台。重启后实测同一问题 5 条消息内结束，无 422、无递归。
- 预防：工具边界先做参数校验，非法值在本地修正，不把 4xx 当可重试；UI 侧遇到 4xx 应直接返回错误而不是继续调工具。
- 版本节点：未提交。

### P32 OCR 只存了整页文本，没有把原始 JSON 交给模型
- 现象：用户要求“上传 PDF → 百度 OCR → 识别后的 JSON → DeepSeek 分析”，但之前 `BaiduOCRProvider` 只把 `words_result` 拼成整页文本存 `pages`，OCR 的 `probability` / `location` 全部丢弃，也没有独立脚本可单跑。
- 原因：OCR 适配层按“给抽取提供文本”设计，接口只返回 `{页码: 文本}`；主流程沿用原文拼接提示词。
- 处理：`BaiduOCRProvider` 新增 `ocr_pdf_json`（`pdf_file` + `pdf_file_num` + `probability=true`，返回 `words/probability/location`）；新增 `scripts/ocr_json_pipeline.py`，先落原始 OCR JSON，再把逐行 JSON（page/min_conf/lines）交给 DeepSeek，输出 Schema 2.2 报告。复跑 S62：15/2/4/10/12/5/18，0 警告，prompt 15,828 token。
- 预防：涉及“原始响应”的需求，先落原始 JSON 再谈解析；脚本输出固定两份文件（`*_ocr.json`、`*_report.json`），避免只留加工结果。
- 版本节点：未提交。

### P31 提示词硬性“每类最多 10 条”导致明细被截断、勾稽全红
- 现象：15 页公开样本识别结果只有 380 行，`credit_details`/`query_records` 各 10 条，和概要的 15 账户、13 查询对不上，3 条勾稽警告把汇总字段打成 `uncertain`；用户反馈“JSON 只有两百多行，明显不对”。
- 原因：`extract.py` 的旧版用户提示词（已删除）写着“各最多 10 条、总输出不超过 3000 字”，模型严格照做；同时担保责任/被追偿没有独立数组，只能混进 `credit_details`，条数天然对不上。
- 处理：删掉条数/字数上限，改为“有多少条输出多少条，不得省略、截断、合并”；Schema 升到 2.1，新增 `recovery_records`（被追偿）与 `guarantee_records`（担保责任），勾稽直接比对这两个数组。复跑 S58：15/2/4 条、查询 12 条、0 警告、499 行；后续 S59 扩到 Schema 2.2（账户 19 键 + `glossary`）。
- 预防：明细完整性写进 skill 且要求“汇总=明细条数”；新增 `test_guarantee_count_checked_against_guarantee_records`；每次改提示词/ skill 后必须重启 8021 并用公开样本复跑，检查 `warnings` 是否为 0。
- 版本节点：未提交。

### P30 装完 sentence-transformers 后测试卡死，全量从 10 秒变 8 分钟
- 现象：依赖装好后 `pytest -q` 长时间无输出、CPU 持续占用；单个 `test_extract.py` 用例也卡住。
- 原因：测试默认 `EMBEDDING_MODEL=BAAI/bge-m3` 是远程仓库 ID，`SentenceTransformer` 初始化时尝试联网下载/重试；本机到 HuggingFace 不通，卡在重试与 DNS 超时。
- 处理：`BGEM3Embedder._ensure_model` 先判断模型名是否为本机目录，不是就直接抛 `EmbeddingUnavailable`，请求期不再联网；测试恢复 10 秒、73 passed。
- 预防：模型只允许本地目录（报告数据不出网，模型也不临时下载）；新增用例 `test_remote_model_id_is_not_downloaded_at_request_time`，断网环境必须能跑全量测试。
- 版本节点：未提交。

### P29 httpx INFO 日志把百度 OCR 的 access_token 打进控制台
- 现象：识别服务日志出现 `POST https://aip.baidubce.com/rest/2.0/ocr/v1/accurate_basic?access_token=24.7fcc...`。
- 原因：根日志级别 INFO，`httpx` 在 INFO 记录完整请求 URL，令牌在查询串里；脱敏过滤器只覆盖证件号和手机号，不认 URL 参数。
- 处理：`setup_logging()` 把 `httpx` / `httpcore` 固定为 WARNING；新增 `test_httpx_url_with_access_token_not_logged_at_info`，并做反向验证（改回 INFO 时测试必须变红）。
- 预防：第三方请求库默认 WARNING；日志里出现 `access_token=`、`token=`、`key=` 一律按事故处理；新增外部接口时先看它的日志级别。
- 版本节点：未提交。

### P28 BGE-M3 权重从 hf-mirror 下载只有约 30KB/s
- 现象：`Invoke-WebRequest` 从 hf-mirror 下 95MB 权重，5 分钟只下 6MB；BGE-M3 约 2.3GB，按此速度要两小时以上。
- 原因：hf-mirror 对本机连接限速，且 PowerShell 5 的 `Invoke-WebRequest` 大文件吞吐更差；pip 走阿里云约 160KB/s，ModelScope 分片实测约 1.5MB/s。
- 处理：模型改用 `BAAI/bge-small-zh-v1.5`（24M 参数、512 维、CPU 推理足够快），数字权重改从 ModelScope 用 `curl.exe` 下载到 `data/models/bge-small-zh-v1.5`；约 70 秒完成。
- 预防：下载大模型先用 `curl -r 0-10485759` 测 10MB 的实际速度再决定源；国内优先 ModelScope，hf-mirror 只作备选；不把服务启动依赖放在大模型下载上，没下完就用 BM25 跑通。
- 版本节点：未提交。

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
- 版本节点：未提交。

### P25 壳健康检查读 .env 报 INI 语法错误并泄露路径
- 现象：`health.php` 用 `parse_ini_file` 读 `backend/.env`，页面报 `syntax error, unexpected '!' ... on line 12`，并把绝对路径回显到响应里。
- 原因：CRMEB 的 `.env` 是 ThinkPHP 格式，值里带 `!`、`#` 等字符，不是标准 INI；PHP 警告受 `display_errors` 影响直接输出。
- 处理：改成逐行解析（识别 `[SECTION]` 与 `KEY = value`，去引号），健康检查恢复正常 200；对外不返回异常细节。
- 预防：壳侧读 `.env` 一律用框架 `Env` 或自写解析，不用 `parse_ini_file`；线上 `display_errors=Off`，避免路径与堆栈外泄。
- 版本节点：未提交。

### P24 200DPI PNG 拼出的扫描测试样本超过上传上限
- 现象：把 200DPI 页面渲染成 PNG 再插回 PDF，3 页生成 34.8MB，超过 20MB 上传上限，无法用来验证 OCR。
- 原因：PNG 无损、体积大，逐页嵌入 PDF 后没有再次压缩。
- 处理：测试样本改为 150DPI JPEG，3 页共 185KB；产品侧 20MB 上限保持不变。
- 预防：造扫描测试件统一用 JPEG；需要高分辨率时先压缩再嵌入，避免把测试件问题误判成上传逻辑 bug。
- 版本节点：未提交。

### P23 faiss-cpu 从 PyPI 直连下载长时间卡住
- 现象：`pip install faiss-cpu numpy` 停在 17.1MB 的 wheel 下载十余分钟无进展，命令只能转后台。
- 原因：PyPI 直连在本机网络下不稳定；`--timeout`/`--retries` 对持续低速下载帮助有限。
- 处理：停止后改用阿里云镜像 `https://mirrors.aliyun.com/pypi/simple/`，`faiss-cpu 1.16.1`、`numpy 2.5.5` 安装成功。
- 预防：`requirements.txt` 固定依赖；README 记录本次可用镜像与安装命令；大 wheel 安装失败先换镜像，不要反复重试直连。
- 版本节点：未提交。

### P22 模型输出为空/被截断导致 JSON 解析失败
- 现象：真实模型抽取时日志出现 `finish_reason=length`，随后 `LLM_TIMEOUT: 模型输出不是合法 JSON`；`usage` 显示 `reasoning_tokens=8192`，`content` 为空。
- 原因：`deepseek-flash` 默认开启思考，输出预算先被 reasoning 吃满；`max_tokens=4096/8192` 都不够，content 为空或截断。解析器也只接受纯 JSON，无法处理围栏外夹带的解释文字。
- 处理：请求体加 `"thinking": {"type": "disabled"}`，关掉思考后同样的提示词 672 token 完成；输出上限保留 8192；提示词限制数组条数与字段长度；解析器兼容 Markdown 围栏与前后解释文字。复跑成功。
- 预防：抽取类调用固定关闭思考；每次记录 usage（含 reasoning tokens），出现 `finish_reason=length` 记日志；解析器必须有围栏/夹带文字的用例。
- 版本节点：未提交。

### P21 模型调用期间查询任务报 database is locked
- 现象：卡 4 实跑时，任务仍在 `processing`，并发 `GET /v1/jobs/{id}` 返回 500，日志 `sqlite3.OperationalError: database is locked`。
- 原因：流水线把 `pages` 写入后未提交，就进入耗时十几秒的模型调用；写事务一直占着 SQLite 写锁，状态查询的审计写入拿不到锁。
- 处理：`replace_pages` 后立即 `commit()`；数据库连接 `timeout` 调到 10 秒；新增“模型调用期间另一连接写库”的回归测试。
- 预防：耗时外部调用前必须结束数据库事务；连接统一带等待超时；写操作集中在短事务内。
- 版本节点：未提交。

### P20 板块切分把“查询记录条数：2”当成标题
- 现象：卡 4 实跑返回的板块为 `报告头@1、信息概要@1、查询记录@1、信贷交易信息明细@2`，`查询记录` 页码错误。
- 原因：标题匹配只按关键词包含判断，数据行“查询记录条数：2”长度也在阈值内，被误判为板块标题。
- 处理：标题行不允许含冒号或数字；默认从“报告头”开始，未命中任何标题时整份归“全文”；新增回归测试。
- 预防：标题识别必须先排除数据行特征（冒号、数字）；板块切分用例固定断言板块顺序与页码。
- 版本节点：未提交。

### P19 电子版短文本页被判为扫描页，走 OCR 后因无密钥失败
- 现象：卡 3 单测里，含 `credit report page 1`（21 字符）的电子 PDF 上传后任务 `failed`、`OCR_FAILED`，而不是按电子页成功解析。
- 原因：`OCR_MIN_CHARS` 默认 30，文本长度低于阈值即视为扫描页；测试样本文字过短，触发了 OCR，而本机没有百度密钥。
- 处理：测试样本文字加长到阈值以上；把“短文本页会走 OCR、阈值可配”写进 README「最容易坏在哪」和 `.env.example`。
- 预防：规则化到 README 与配置说明；涉及 OCR 的测试必须显式覆盖“文本页不进 OCR”和“扫描页进 OCR”两种情况。
- 版本节点：未提交。

### P18 损坏 PDF 上传后临时文件删不掉（WinError 32）
- 现象：上传 `%PDF-1.7 broken content`，接口返回 500，日志尾部是 `PermissionError: [WinError 32] 另一个程序正在使用此文件`，位置在临时文件 `unlink()`。
- 原因：PyMuPDF 用文件路径打开损坏 PDF 时抛异常并仍有句柄未释放；Windows 上文件被占用就无法删除，清理代码又把原始错误盖掉。
- 处理：`inspect_pdf` 改为 `pymupdf.open(stream=path.read_bytes(), filetype="pdf")`，不再持有文件句柄；临时文件清理加 `try/except OSError`，清理失败不覆盖业务错误。修复后损坏文件正确返回 `FILE_CORRUPT`。
- 预防：Windows 上解析 PDF 一律用字节流；清理临时文件必须容错；损坏 PDF 用例已进 `tests/test_jobs.py`。
- 版本节点：未提交。

### P17 首次安装依赖时清华源返回 “No matching distribution”
- 现象：在 `middle-platform/recognition-api` 建好 `.venv` 后，用清华源安装 `fastapi` 报 `Could not find a version that satisfies the requirement fastapi<1.0,>=0.115 (from versions: none)`，本机 pip 24.3.1。
- 原因：该次请求清华源未返回可用索引（与 P9 的“镜像未同步”同类），不是版本约束写错。
- 处理：改用默认 PyPI 安装，成功装到 FastAPI 0.165.2 / uvicorn 0.56.0 / pydantic 2.14.4。
- 预防：本项目依赖安装命令固定写默认 PyPI（已记进 recognition-api 的 README）；镜像只在验证可用后再用。
- 版本节点：未提交。

## H5 首屏

### P16 H5 首屏 8–10 秒白屏（误以为样式丢失）
- 现象：H5 首页打开后长时间只有 Logo、搜索框和底部 TabBar，轮播图、分类图标、商品区空白，看起来像“样式没了”；约 10 秒后才完整。
- 原因：PHP 内置服务器（`php think run`）单线程，H5 首屏 14 个接口串行排队；单请求还有约 0.75–1 秒的框架启动开销（autoload 80ms + ThinkPHP 初始化约 740ms），累计 8–10 秒。样式本身没有丢，14 个请求最终全部 200。
- 处理：后端改为 nginx（8011）+ 4 个 php-cgi（9000–9003）轮询，并在 `tools/php84/php.ini` 启用 opcache；启动脚本 `tools/start-backend.bat`。复测 FCP 2.6 秒、商品区 3.7 秒，并发 6 个接口总耗时 1.96 秒。
- 预防：本地后端统一走 `tools/start-backend.bat`，不再用 `php think run`；首屏验收固定看 FCP 与商品区出现时间，不以“页面有内容”代替。
- 版本节点：未提交。

## 管理端

### P15 管理端登录后 30 秒超时（内置 MCP 回环）
- 现象：管理端登录后请求 `/adminapi/aiagent/options` 报 `Maximum execution time of 30 seconds exceeded`，错误定位 `RemoteMcpClient.php:260`；同日 warning 为 `MCP Server 请求失败: Operation timed out after 15000 milliseconds with 0 bytes received`。
- 原因：`eb_ai_mcp_server` 的 builtin 记录地址为 `http://127.0.0.1:8011/api/mcp`，指向同一个单线程 PHP 内置服务器；`tools` 缓存为空时 `autoSyncBuiltinTools()` 在 Web 请求内发起自调用，服务器被当前请求占住无法响应，候选地址各等 15 秒，累计 30 秒触发 fatal。
- 处理：用独立 CLI 进程执行 `McpServerServices::syncTools(1)`（临时脚本 + `tools/php.cmd`），把 57 个内置工具写入 `tools` 缓存；复测 `AgentChatService::options()` 耗时 61ms，`tool_count=57`。
- 预防：内置 MCP 工具缓存为空时不许经 Web 触发同步，必须走 CLI 独立进程；验收固定测 `/adminapi/aiagent/options` 响应 < 1 秒。
- 版本节点：未提交。

## 登录页

### P14 登录页 814px 下布局溢出、不居中
- 现象：814px 宽时仍走 `>768` 的 swiper 布局，背景图左溢约 48px，logo 贴右边缘，登录卡片不居中。
- 原因：响应式断点设得过低，768–1200px 仍启用左侧 swiper；该区间宽度不足以同时容纳 swiper 和表单。
- 处理：把 `containerSamll`、swiper `v-if`、canvas 背景三处断点统一从 768 改为 1200；814px 下走 `containerBig`，卡片居中。
- 预防：登录页验收固定测 814/1024/1440 三档；核心前端补丁记录在 WORK.md 的已批准例外。
- 版本节点：未提交。

## 收尾环境

### P13 Redis 不是 Windows 服务且监听 0.0.0.0
- 现象：Windows `Get-Service` 查不到 Redis；`netstat` 只有 `127.0.0.1:6379`；WSL 内进程为 `redis-server 0.0.0.0:6379`，`protected-mode no`。
- 原因：Redis 以 WSL 前台进程运行，未注册 Windows 服务；WSL 内默认绑 0.0.0.0。
- 处理：已加固：配置文件 `/etc/redis/credit.conf`，绑定 `127.0.0.1`、`protected-mode yes`、32 位随机密码；PHP `PING` 成功，不带密码返回 `NOAUTH`；Windows `127.0.0.1` 可连，LAN 仍不可达。
- 预防：上线前必须换强密码、收紧绑定到 127.0.0.1 或加防火墙；把“绑定地址/密码/防火墙”加入上线检查清单。
- 版本节点：未提交。

### P11 WSL Redis 守护进程随 WSL 退出
- 现象：`redis-server --daemonize yes` 启动后 `PING` 返回 `PONG`，但过一会儿再连就 `Connection refused`。
- 原因：Redis 是 WSL 里的守护进程，WSL 在命令退出/空闲后整体停止，进程跟着消失；Windows 侧没有 Redis 服务。
- 处理：改为前台运行 `redis-server ...`，并保持该 WSL 进程不退出；启动命令已写进 README/WORK。
- 预防：本地启动文档不再使用 `--daemonize yes`；需要开机自启时再单独做 Windows 计划任务。
- 版本节点：未提交。

### P12 H5 5173–5175 绑定报 EACCES
- 现象：H5 启动报 `Error: listen EACCES: permission denied 127.0.0.1:5173`，换 5174 仍报错。
- 原因：本机系统拒绝 5173–5175 这几个端口绑定；Node 实测 8080/3001/4173 可用。
- 处理：H5 改用 `npm run dev:h5 -- --port 8080`，地址变为 `http://127.0.0.1:8080/`。
- 预防：启动前用 Node 绑一次端口；README/WORK 已改为 8080。
- 版本节点：未提交。

## 中台接入

### P7 Next dev 用 127.0.0.1 打开时按钮无反应
- 现象：`http://127.0.0.1:3000` 页面能加载，但“Open Configuration”点击无反应；控制台无 JS 报错；Next 日志提示 `Blocked cross-origin request ... from "127.0.0.1"`，HMR WebSocket 握手失败。
- 原因：Next 16 dev 默认只允许 `localhost` 作为 dev origin，`127.0.0.1` 的 JS chunk 与 HMR 被拦截，hydration 中断。
- 处理：改用 `http://localhost:3000`；并在 `next.config.ts` 增加 `allowedDevOrigins: ["127.0.0.1"]`。
- 预防：README/WORK 写明优先用 localhost；验收时检查按钮 React props 是否存在，不只看页面 200。
- 版本节点：未提交。

### P8 LangGraph 在 Windows 缺 colorama 启动失败
- 现象：`langgraph dev` 启动到日志配置时报 `SystemError: ConsoleRenderer with colors=True on Windows requires the colorama package installed`。
- 原因：`structlog` 的 ConsoleRenderer 在 Windows 需要 colorama，`langgraph-cli` 未自动带入。
- 处理：`pip install colorama`，并写入 `requirements.txt`。
- 预防：Windows 启动验收固定跑一次 `langgraph dev`；requirements 保留 colorama。
- 版本节点：未提交。

### P9 依赖安装源与 peer 依赖冲突
- 现象：Yarn 官方源长时间卡在 Fetching；npm 报 `@eslint/js@10` 与 `eslint@9` 的 ERESOLVE；pnpm 报 `ERR_PNPM_OTHER_PM_EXPECTED`。
- 原因：外网源慢；npm 未按 yarn.lock 解析导致 peer 冲突；仓库 `packageManager` 指定 yarn。
- 处理：前端用 `npm install --legacy-peer-deps --registry=https://registry.npmmirror.com`；后端用官方 PyPI（清华源缺 `deepagents>=0.6.12`）。
- 预防：安装命令写进 README；新包先查官方源版本，不假设镜像已同步。
- 版本节点：未提交。

### P10 模型 ID 与口头名称不一致
- 现象：约定用 V4.1-Flash，但该 Key 的 `/models` 只返回 `deepseek-flash` 和 `deepseek-v4-pro`，`deepseek-v4.1-flash` 不可直接调用。
- 原因：供应商公开模型 ID 与产品称呼不一致。
- 处理：改用 `deepseek-flash`，禁用 `deepseek-v4-pro`；直接对话与 LangGraph 端到端均验证通过。
- 预防：配置模型前先请求 `/models`；把 ID 映射写进 README/WORK。
- 版本节点：未提交。

## 第 1 轮壳安装

### P1 MySQL root 密码不可用
- 现象：用户提供的 root 密码登录被拒，无法直接建库。
- 原因：本机 MySQL root 密码与用户记忆不一致；MySQL 只保存密码哈希，无法反查。
- 处理：用可连通的账号新建 `crmeb` 库和 `crmeb@localhost` 专用账号，密码只写入 `backend/.env`。
- 预防：写进规则——新项目统一建专用账号，root 只用于一次性建库，不写入项目文件。
- 版本节点：未提交。

### P2 建表报 Invalid default value for 'add_time'
- 现象：安装到 `eb_system_route` 时失败，提示 `Invalid default value for 'add_time'`。
- 原因：MySQL 8 默认 `sql_mode` 含 `STRICT_TRANS_TABLES`、`NO_ZERO_DATE`，与 CRMEB 的建表 SQL 不兼容。
- 处理：执行 `SET PERSIST sql_mode='NO_ENGINE_SUBSTITUTION';` 后重跑安装。
- 预防：变成自动检查——启动前核对 `@@GLOBAL.sql_mode`，README 与 `WORK.md` 已写明该前置条件。
- 版本节点：未提交。

### P3 客户端一次执行多条 SQL 报 1064
- 现象：`CREATE USER ...; GRANT ...; FLUSH PRIVILEGES;` 一起执行，报 1064，错误位置指向第二条。
- 原因：客户端把多条语句当成一条发送，未逐条执行。
- 处理：改为每次只选中一条执行，或使用客户端的“执行脚本”模式。
- 预防：写进规则——安装文档中的 SQL 一律逐条执行，不整段粘贴。
- 版本节点：未提交。

### P4 前端启动路径写错
- 现象：`crmeb-v8\admin`、`crmeb-v8\view\uni-app` 不存在，npm 报 ENOENT。
- 原因：实际目录是 `crmeb-v8\frontend\admin` 和 `crmeb-v8\frontend\uni-app`。
- 处理：按实际目录启动，命令已写入 `WORK.md` 和 `README.md`。
- 预防：写进规则——启动命令必须先 `Test-Path` 校验目录，文档只写实测过的路径。
- 版本节点：未提交。

### P5 Redis 停止后接口静默返回空数据
- 现象：停止 Redis 后请求 `/api/v2/index`，仍返回 200 和空数据（`fastList: []`、`site_name: ""`），H5 首页空白。
- 原因：`CacheService::remember` 捕获异常后执行默认值；首页 `getDiyData` 的 catch 只在 APP-PLUS 设置错误态，H5 不处理。
- 处理：新增 `backend/modules/credit/` 的 RedisGuard，`/api`、`/adminapi` 在 Redis 不可用时返回 503；首页 `getDiyData` 失败设置 `errorNetwork`，PageDesign 显示具体错误并支持重新连接。
- 预防：S5 回归用例（Redis 停止→503+错误页；恢复→200+首页）；第 2 轮补 `/health`。
- 版本节点：未提交。

### P6 503 被 CORS 预检拦截，页面只显示“请求失败”
- 现象：后端已返回 503，但 H5 只显示“请求失败”，拿不到“缓存服务不可用”。
- 原因：503 提前返回未带 CORS 头；OPTIONS 预检也被 RedisGuard 拦成 503，浏览器拦截后续请求。
- 处理：503 响应加 `AllowOriginMiddleware::corsHeaders()`；OPTIONS 直接返回 200，不查 Redis。
- 预防：测试用例覆盖带 Origin 的 OPTIONS 与 GET；所有提前返回的错误响应统一带 CORS。
- 版本节点：未提交。
