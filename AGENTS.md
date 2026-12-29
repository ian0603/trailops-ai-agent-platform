# AGENTS.md

本文件給在本 repo 工作的 coding agent（Muse、Codex 或其他工具）閱讀。

## 專案目標

TrailOps AI 是登山用品電商的企業 AI Agent 平台。核心不是單一聊天模型，而是可稽核的 harness：Orchestrator、Worker Skills、兩個 MCP Server、RAG、工具權限、狀態持久化、評估與自我改進。

## 重要目錄

- `trailops/agent.py`：Agent loop、Worker 委派、批准與狀態續跑。
- `trailops/mcp_catalog.py`：商品、庫存、RAG MCP Server。
- `trailops/mcp_orders.py`：購物車、訂單、危險操作 MCP Server。
- `trailops/rag.py`：文件切塊、向量檢索與附引用回答。
- `trailops/eval.py`、`trailops/redteam.py`：評估與紅隊測試。
- `skills/*/SKILL.md`：Worker 的行為規則。
- `rules/v1.md`：只用於重現失敗的基準；`rules/v2.md`：正式規則。
- `docs/EVAL.md` 與 `docs/evidence/`：評估報告與證據，不要手寫假數字。

## 修改規則

1. 修改推薦邏輯時，同時檢查 `skills/`、`rules/v2.md`、Agent eval 與紅隊題目。
2. 價格、庫存、規格與政策只能來自 `data/products.json` 或 `data/docs/`，不得在 prompt 裡編造。
3. `apply_discount`、`cancel_order`、`issue_refund` 必須保留真人批准與 `approval_id` 檢查。
4. 不要把 v1 改成安全版本；它是自我改進前後比較的失敗基準。
5. 新增工具時，補上 MCP input schema、權限分類、測試與 README 評分對照。
6. 新增文件或商品時，補上 RAG/Agent eval 題目，避免只增加資料不驗證。
7. 不要 commit `.env`、API key、資料庫檔或真實顧客資料。
8. 保持核心 demo 可離線執行；LLM 只能是可選增強，不能成為測試前置條件。

## 驗證指令

```bash
python -m unittest discover -s tests -v
python -m trailops.demo
python -m trailops.eval
python -m trailops.redteam
docker compose config --quiet
docker build -t trailops-ai:1.0.0 .
kubectl kustomize k8s/overlays/local
```

若修改評估、demo 或監測數字，執行：

```bash
python -m pip install pillow
python scripts/generate_evidence.py
```

## 完成定義

- 測試通過。
- v2 Agent eval 維持 10/10，紅隊 ASR 維持 0%。
- README 的評分對照仍指向正確檔案與證據。
- Docker Compose 一行指令可啟動，Web UI 可完成玉山裝備 demo。
- 危險操作仍停在 `waiting_approval`，批准後可由新程序續跑。
