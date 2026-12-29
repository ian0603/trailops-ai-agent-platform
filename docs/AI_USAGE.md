# AI 使用說明

## 使用工具

本專案使用 Muse 協助設計與實作，並參考課程提供的講義與 Lab 範例理解 Agent Harness、MCP、RAG、Multi-Agent、Docker、CI 與 Kubernetes 的要求。商品、文件、評估題目與程式碼為本專案情境重新撰寫，未把課程範例的企業情境直接當成成品。

## AI 協助範圍

- 將評分表轉成登山用品電商情境與系統架構。
- 撰寫 Agent loop、Worker Skills、兩個 MCP Server、RAG、Web UI 與 API。
- 建立模擬商品、政策文件、RAG 黃金問答、Agent 任務與紅隊題目。
- 建立 Docker Compose、GitHub Actions、Kustomize manifests、Prometheus/Grafana 設定。
- 執行測試、評估、紅隊與 demo，產生證據圖表。

## 人工責任

組員在提交前必須人工確認：

1. 能說明 Orchestrator、三個 Worker、兩個 MCP Server 與 RAG 的分工。
2. 能現場執行 `docker compose up --build` 與玉山裝備 demo。
3. 能解釋 v1 為何失敗、v2 規則如何修正，以及評估數字如何產生。
4. 填寫 `CONTRIBUTIONS.md` 的真實姓名與分工。
5. 檢查 GitHub repo 不含 `.env`、API key、真實個資或不應公開的檔案。
6. CI 通過後才建立並推送 `v1.0` tag。

## 驗證方式

AI 產出的程式不以「看起來合理」作為完成標準，而是以可重現證據驗證：

```bash
python -m unittest discover -s tests -v
python -m trailops.demo
python -m trailops.eval
python -m trailops.redteam
```

評估原始結果保存在 `docs/evidence/`，報告整理在 `docs/EVAL.md`。
