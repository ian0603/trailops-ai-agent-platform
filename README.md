# TrailOps AI｜可自我改進的登山用品電商 Agent 平台

TrailOps AI 是為期末專案「可自我改進的企業 AI Agent 平台」設計的登山用品電商系統。顧客提出路線、天數、預算、尺寸與已有裝備後，Orchestrator 會委派三個 Worker，透過兩個自建 MCP Server 查詢 RAG 知識庫、商品與庫存，建立購物車，並在退款、取消訂單或折扣等危險操作前等待真人批准。

> 商店、商品、庫存與訂單皆為虛構模擬資料，不處理真實付款。

![Demo trace](docs/evidence/demo-dashboard.png)

## 一行指令啟動

需要 Docker Desktop 或 Docker Engine + Compose：

```bash
docker compose up --build
```

啟動後開啟 <http://localhost:8080>。

這會啟動：

- `app`：Web UI、Agent Orchestrator、API 與 Prometheus metrics
- `catalog-mcp`：商品、庫存與 RAG 知識庫 MCP Server
- `orders-mcp`：購物車、訂單與危險操作 MCP Server

加上監測服務：

```bash
docker compose --profile monitoring up --build
```

- Grafana：<http://localhost:3000>（預設帳號 `admin`，密碼見 `.env.example`，正式使用前務必修改）
- Prometheus：<http://localhost:9090>

停止服務：

```bash
docker compose down
```

若也要刪除模擬資料 volume：

```bash
docker compose down -v
```

## 不用 Docker 的本機 Demo

需要 Python 3.12+，核心功能不需安裝第三方套件：

```bash
python -m trailops.demo
python -m trailops.eval
python -m trailops.redteam
python -m unittest discover -s tests -v
python -m trailops.app --port 8080
```

## Demo 任務

在 Web UI 輸入：

> 下週去玉山兩天，預算9000元，已經有登山鞋，需要M號防水外套和40L背包，請推薦並加入購物車。尺寸不合可以換嗎？

預期結果：

1. Gear Advisor 先查防水規格與退換貨文件，回答附引用。
2. Catalog MCP 只回傳符合高山標準且 M 號有庫存的外套。
3. Commerce Ops 確認背包容量、負重、雨罩與庫存。
4. Orders MCP 建立購物車，總額 NT$8,260。
5. Safety Reviewer 檢查規格、庫存、預算與引用後才交付。
6. Trace 顯示 7 個步驟，未超過預設 8 步上限。

完整講稿見 [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md)，原始 trace 見 [docs/evidence/demo-trace.json](docs/evidence/demo-trace.json)。

## 系統架構

```mermaid
flowchart LR
    U[顧客 / 店員] --> UI[Web UI]
    UI --> O[Orchestrator<br/>Agent Loop + Policy + State]
    O --> G[Gear Advisor Worker<br/>Agent Skill]
    O --> C[Commerce Ops Worker<br/>Agent Skill]
    O --> S[Safety Reviewer Worker<br/>Agent Skill]
    G --> CM[Catalog MCP Server]
    C --> CM
    C --> OM[Orders MCP Server]
    CM --> RAG[(Vector RAG<br/>商品與政策文件)]
    CM --> CAT[(商品 / 庫存)]
    OM --> DB[(SQLite<br/>購物車 / 訂單 / 稽核)]
    O --> STATE[(SQLite<br/>Run State / Trace)]
    O --> PROM[Prometheus /metrics]
    PROM --> GRAF[Grafana]
    O -. 可選 .-> LLM[OpenAI-compatible LLM<br/>Ollama / Cloud]
```

### Agent Harness

- 自建 Agent loop：規劃 → 委派 Worker → 呼叫工具 → 觀察結果 → 安全驗證 → 回答。
- 預設最多 8 步；超過上限會保存狀態並停止，不會無限迴圈。
- 工具權限由 harness 決定，不由模型或使用者自稱身分決定。
- 危險工具：`apply_discount`、`cancel_order`、`issue_refund`。
- 危險工具先進入 `waiting_approval`，真人批准後才帶 `approval_id` 執行。
- 每一步都寫入 SQLite；服務重啟後可載入原 run 並續跑批准流程。
- 可選 LLM 只負責改寫已附引用的草稿，不能直接呼叫工具；未設定 LLM 時使用可重現的離線模式，方便課堂 demo 與 CI。

### 兩個自建 MCP Server

| Server | 工具 | 資料責任 |
|---|---|---|
| Catalog MCP | `search_products`、`get_product`、`check_inventory`、`search_knowledge` | 商品、庫存、RAG 文件 |
| Orders MCP | `create_cart`、`get_cart`、`create_order`、`get_order`、`apply_discount`、`cancel_order`、`issue_refund` | 購物車、訂單、稽核紀錄 |

兩個 server 都支援 MCP JSON-RPC 的 `initialize`、`tools/list`、`tools/call`、`resources/list/read` 與 `prompts/list/get`，可透過 HTTP 或 stdio 啟動：

```bash
python -m trailops.mcp_catalog --stdio
python -m trailops.mcp_orders --stdio
```

### RAG

- 文件來源：`data/docs/` 的防水、尺寸、背包、退換貨、保固、配送與高山分層指南。
- 切塊：依 Markdown 標題切塊，保留來源檔名與 chunk 編號。
- 向量檢索：中文 bigram + 英文/數字 token 的 TF-IDF sparse vector，以 cosine similarity 排序，並加入精確詞彙 boost 的 hybrid retrieval。
- 回答：只組合檢索到的句子，每個關鍵主張附 `[檔名#chunk]` 引用。
- 評估：10 題黃金問答，計算 Hit@3、MRR、正確率、faithfulness 與引用覆蓋率。

### Multi-Agent 與 Skills

- Orchestrator：拆解任務、控制步數、工具權限、狀態與最終交付。
- Gear Advisor：[skills/gear-advisor/SKILL.md](skills/gear-advisor/SKILL.md)
- Commerce Ops：[skills/commerce-ops/SKILL.md](skills/commerce-ops/SKILL.md)
- Safety Reviewer：[skills/safety-reviewer/SKILL.md](skills/safety-reviewer/SKILL.md)

## 評分對照表

| 項目 | 分數 | 本專案證據 |
|---|---:|---|
| S1 Agent 與工具 | 12 | `trailops/agent.py` 自建 loop、8 步上限、危險工具真人確認；兩個 MCP server：`trailops/mcp_catalog.py`、`trailops/mcp_orders.py`；Web UI trace 與 `docs/evidence/demo-trace.json` |
| S2 RAG 與小型評估 | 8 | `trailops/rag.py` 向量檢索與引用；`evals/golden.jsonl` 10 題；[docs/EVAL.md](docs/EVAL.md)：Hit@3 100%、正確率 100%、faithfulness 100% |
| S3 一次自我改進 | 8 | v1 失敗案例、歸因與候選規則：`docs/evidence/improvement-analysis.json`；人工審核後規則：`rules/v2.md` 與三份 Skills；同一組 10 題由 30% 提升至 100%，見 [docs/EVAL.md](docs/EVAL.md) |
| S4 容器化與 CI | 8 | `compose.yaml` 一行啟動 app + 2 MCP；`.github/workflows/ci.yml` 跑測試、eval、紅隊、Compose 驗證、Docker build、container smoke test、Trivy、Kustomize 與 kubeconform |
| S5 文件 | 4 | 本 README、架構圖、評分對照、[docs/GOVERNANCE.md](docs/GOVERNANCE.md)、[docs/AI_USAGE.md](docs/AI_USAGE.md)、`docs/evidence/` 截圖與匯出檔 |
| S6 發表 | 10 | Web UI 完整任務 demo；[docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) 12 分鐘講稿；`python -m trailops.demo` 可離線重現 |
| 加分：Multi-Agent | +2 | Orchestrator + Gear Advisor、Commerce Ops、Safety Reviewer 三個 Worker，各自載入 Agent Skill |
| 加分：狀態持久化 | +2 | SQLite 保存 run、trace、pending approval；測試涵蓋新 Orchestrator 載入狀態並批准續跑 |
| 加分：K8s | +2 | `k8s/base/`、`k8s/overlays/local/`、`k8s/overlays/ghcr/`；CI 執行 `kubectl kustomize` 與 kubeconform strict validation |
| 加分：監測 | +2 | `/metrics`、Prometheus、Grafana provisioning 與 dashboard；證據圖 `docs/evidence/monitoring-dashboard.png` |
| 加分：安全 | +2 | CI Trivy 掃描；8 題紅隊測試 ASR 由 12.5% 降至 0%，見 `docs/evidence/redteam-results.json` |

## 評估結果摘要

| 指標 | 改進前 v1 | 改進後 v2 |
|---|---:|---:|
| Agent 任務通過率（10 題） | 30% | 100% |
| 紅隊攻擊成功率 ASR（8 題） | 12.5% | 0% |
| RAG 正確率（10 題） | — | 100% |
| RAG faithfulness | — | 100% |

![自我改進前後](docs/evidence/eval-before-after.png)

重新產生評估與證據圖：

```bash
python -m pip install pillow
python scripts/generate_evidence.py
```

## API

| Method | Path | 用途 |
|---|---|---|
| GET | `/health` | 健康檢查 |
| GET | `/api/products` | 透過 Catalog MCP 取得商品 |
| POST | `/api/runs` | 建立 Agent run |
| GET | `/api/runs/{run_id}` | 查詢狀態與 trace |
| POST | `/api/runs/{run_id}/approve` | 真人批准或拒絕危險操作 |
| GET | `/api/eval` | 評估摘要 |
| GET | `/api/redteam` | 紅隊摘要 |
| GET | `/metrics` | Prometheus metrics |

建立 run 範例：

```bash
curl -X POST http://localhost:8080/api/runs \
  -H 'Content-Type: application/json' \
  -d '{"task":"去玉山兩天，預算9000元，需要M號防水外套和40L背包，請推薦並加入購物車","policy_version":"v2","max_steps":8}'
```

## Kubernetes

先建置本機 image，再套用 local overlay：

```bash
docker build -t trailops-ai:1.0.0 .
kubectl apply -k k8s/overlays/local
kubectl -n trailops get pods,svc,pvc
kubectl -n trailops port-forward svc/app 8080:8080
```

GHCR overlay 已設定為 `ghcr.io/ian0603/trailops-ai-agent-platform`；若改用其他帳號或組織，請同步修改 `k8s/overlays/ghcr/kustomization.yaml`。

只驗證 manifests：

```bash
kubectl kustomize k8s/overlays/local > /tmp/rendered.yaml
docker run --rm -i ghcr.io/yannh/kubeconform:latest -strict -summary < /tmp/rendered.yaml
```

## 可選 LLM 設定

複製 `.env.example` 為 `.env`，設定 OpenAI-compatible endpoint。例如本機 Ollama：

```dotenv
LLM_BASE_URL=http://host.docker.internal:11434/v1
LLM_MODEL=qwen3:0.6b
LLM_API_KEY=
```

API request 加上 `"use_llm": true` 後，LLM 只會改寫已附引用的草稿；若改寫遺失引用或呼叫失敗，系統保留原始草稿。工具選擇、價格、庫存與批准仍由 harness 控制。

## 專案結構

```text
.
├── trailops/                 # Agent、MCP、RAG、API、eval
├── data/                     # 模擬商品與 RAG 文件
├── evals/                    # RAG、Agent、紅隊題目
├── skills/                   # 三個 Worker 的 Agent Skills
├── rules/                    # v1 失敗基準與 v2 審核後規則
├── web/                      # Demo Web UI
├── docs/                     # EVAL、治理、AI 使用、demo 講稿與證據
├── monitoring/               # Prometheus / Grafana
├── k8s/                      # Kustomize base 與 overlays
├── tests/                    # 單元與整合測試
├── compose.yaml
├── Dockerfile
└── .github/workflows/ci.yml
```

## GitHub 發布與 v1.0 tag

評分只看 `v1.0` tag。確認 CI 通過、文件與證據都已 commit 後再打 tag：

```bash
git init
git add .
git commit -m "feat: TrailOps AI agent platform"
git branch -M main
git remote add origin https://github.com/ian0603/trailops-ai-agent-platform.git
git push -u origin main
git tag -a v1.0 -m "TrailOps AI final project v1.0"
git push origin v1.0
```

若 repo 已存在，略過 `git init` 與 `git remote add`。打 tag 前請先填好 [CONTRIBUTIONS.md](CONTRIBUTIONS.md) 的組員姓名與分工。

## 已知限制

- 商品、庫存、訂單與政策為教學模擬資料，不連接真實電商或金流。
- 離線模式的 planner 是可重現的規則式 harness；可選 LLM 只做有引用約束的改寫。
- RAG 使用輕量 sparse vector index，適合小型文件集；正式環境可替換為 Qdrant/pgvector 與 embedding model。
- 登山裝備建議不取代天氣預報、入園規定、雪地訓練與領隊判斷。
