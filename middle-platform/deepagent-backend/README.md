# Deep Agent 中台后端

LangGraph + DeepSeek Flash，给 `deep-agents-ui` 提供 Agent 服务。

当前 API Key 实际开放的模型 ID 是 `deepseek-flash` 和 `deepseek-v4-pro`；按“只用 flash、禁用 pro”的要求，使用 `deepseek-flash`。抽取类请求固定关闭思考（`thinking=disabled`），否则 reasoning token 会吃满输出上限。

## 工具

Agent 通过 HTTP 调用 `recognition-api`，只读，不直接碰数据库：

- `get_job_status(job_id)`：任务状态。
- `get_report_fields(job_id)`：10 个核心字段、页码、置信度、板块页码与校验警告。
- `list_uncertain_fields(job_id)`：状态不是 `ok` 的字段与冲突值，供人工复核。
- `search_report(job_id, query, top_k)`：报告内 BM25 + FAISS 检索，带页码。
- `search_validated_samples(query, top_k)`：脱敏历史样本，只作参考，不覆盖当前结果。

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `DEEPSEEK_API_KEY` | 空 | 必填，模型密钥；只放 `.env` |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com/v1` | OpenAI 兼容地址 |
| `DEEPSEEK_MODEL` | `deepseek-flash` | 禁止 pro |
| `RECOGNITION_API_BASE` | `http://127.0.0.1:8021` | 识别中台地址 |
| `RECOGNITION_USER_ID` | `deepagent` | 调中台时使用的用户身份，需与上传任务时一致 |
| `RECOGNITION_API_KEY` | 空 | 中台配置了 `API_KEY` 时必填 |

## 启动

```powershell
cd middle-platform\deepagent-backend
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
copy .env.example .env
# 编辑 .env，填入 DEEPSEEK_API_KEY
.\.venv\Scripts\langgraph.exe dev --port 2024
```

- 部署地址：`http://127.0.0.1:2024`
- Assistant ID：`credit`

## 基准评测

用 recognition-api 的 `.venv`（含 PyMuPDF / httpx）跑，合成样本、不碰真实报告：

```powershell
cd middle-platform\recognition-api
.\.venv\Scripts\python.exe ..\evaluation\benchmark.py --base-url http://127.0.0.1:8021
```

每次都新建评测用户强制重新抽取；逐字段打印期望/实际/状态，关键字段（姓名、证件号、报告编号、报告时间）不一致时退出码为 1。提示词或 skill 变更后必须重跑同一批用例。

## 前端

```powershell
cd middle-platform\deep-agents-ui
corepack yarn install --frozen-lockfile --registry https://registry.npmmirror.com
corepack yarn dev
```

打开 `http://localhost:3000`，填部署地址和 Assistant ID。
