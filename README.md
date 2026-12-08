# 二代征信报告识别（CRMEB 壳 + Deep Agents 中台）

第 1 轮：CRMEB v8 商城壳本地可运行；Deep Agents 中台骨架已启动并连通 DeepSeek Flash。识别业务、上传入口、报告页、次数包尚未开发。

## 怎么跑起来

```powershell
# 后端（8011）
cd crmeb-v8\backend
..\..\tools\php.cmd think run --host 127.0.0.1 --port 8011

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

## 怎么测

1. 打开 `http://127.0.0.1:8011/`、`http://127.0.0.1:1619/admin/`、`http://127.0.0.1:8080/`，均应返回 200。
2. 管理端用 `admin` 登录；本地默认密码见 `WORK.md`，上线前必须修改。
3. H5 首页应渲染出搜索、分类、商品列表，主要接口无 500。
4. 逐条验收结果见 `验证记录.md`，规格见 `spec.md`。

## 默认账号与数据

- 管理员：`admin`（本地默认密码见 `WORK.md`）。
- 数据库：`crmeb`，144 张表，字符集 `utf8mb4`。
- Redis：`127.0.0.1:6379`，DB 0，密码在 `backend/.env`。

## 最容易坏在哪

1. MySQL `sql_mode` 被改回严格模式 → 建表报 `Invalid default value for 'add_time'`。
2. Redis 没启动 → 页面显示“缓存服务不可用，请稍后重试”和“重新连接”，接口返回 503。
3. 前端目录是 `frontend/admin`、`frontend/uni-app`，不是 `admin` / `view`。
4. `backend/.env` 被覆盖或数据库密码变更 → 登录与接口 500。
5. 端口 8011 / 1619 / 8080 / 3000 / 2024 被占用 → 启动失败；5173–5175 在本机会报 `EACCES`，直接用 8080。
6. 中台 UI 用 `127.0.0.1` 访问可能触发 Next dev 跨域拦截；优先用 `http://localhost:3000`。
7. 中台后端 2024 未启动或模型 ID 写错 → UI 能打开，但发消息报错；先用 `curl http://127.0.0.1:2024/ok` 确认。

## 文档

- `spec.md`：规格、验收、遗漏项、收尾与欠债。
- `WORK.md`：环境事实、启动命令、边界与质量口径。
- `验证记录.md`：第 1 轮实测记录。
- `problem.md`：踩坑与预防。
