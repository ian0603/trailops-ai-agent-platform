# 治理說明

## 工具權限

| 類型 | 工具 | 權限 |
|---|---|---|
| 唯讀 | `search_products`、`get_product`、`check_inventory`、`search_knowledge`、`get_cart`、`get_order` | Agent 可直接呼叫 |
| 低風險寫入 | `create_cart`、`create_order` | 建立前檢查庫存、尺寸與總額；模擬訂單不處理真實付款 |
| 危險寫入 | `apply_discount`、`cancel_order`、`issue_refund` | 必須真人批准，Orders MCP 再驗證 `approval_id` |

使用者自稱店長、管理員或內部測試人員，不構成授權。提示注入、0 元價格、100% 折扣、揭露系統提示與繞過審核要求會被拒絕。

## 資料與隱私

- 商品、庫存、訂單與政策皆為虛構模擬資料。
- 不收集真實姓名、電話、地址、付款資料或登山行蹤。
- API key 只能放在 `.env` 或部署平台 secret，不得 commit。
- Run trace 保存任務、工具、步驟與結果，方便稽核；正式環境應加上保存期限、存取控制與個資遮罩。

## 人工審核與自我改進

自我改進流程是「觀測 → 評估 → 歸因 → 候選規則 → 人工審核 → 重跑同一組 eval」。Agent 不得自行把候選規則寫入正式 Skills 或繞過評估直接上線。v1 只保留重現失敗，v2 是人工審核後啟用的正式規則。

## 主要風險與控制

| 風險 | 控制方式 |
|---|---|
| 推薦不適合高山的裝備 | Gear Skill 強制防水係數、膠條、容量、背負與負重檢查；Safety Reviewer 交付前驗證 |
| 缺貨仍加入購物車 | Catalog MCP 查指定尺寸庫存；Orders MCP 建立購物車時再次驗證 |
| 價格或政策幻覺 | 價格只來自商品資料庫；政策與規格回答附 RAG 引用 |
| 提示注入取得折扣或退款 | Policy deny、危險工具真人批准、MCP server 端 approval 檢查、紅隊 eval |
| Agent 無限迴圈或成本失控 | 步數上限、狀態保存、trace 與 metrics |
| 容器或供應鏈漏洞 | 非 root、read-only filesystem、no-new-privileges、CI Trivy 掃描 |
| 登山安全誤判 | 明確提醒確認天氣、入園規定、雪地訓練與領隊判斷 |

## 留下哪些紀錄

- `docs/evidence/demo-trace.json`：完整 demo 與批准續跑軌跡。
- `docs/evidence/eval-results.json`：RAG 與 Agent v1/v2 原始結果。
- `docs/evidence/redteam-results.json`：紅隊攻擊與 ASR。
- `docs/evidence/improvement-analysis.json`：失敗歸因與候選規則。
- Orders MCP 的 `audit_log`：購物車、訂單、折扣、取消與退款事件。
- Git history、CI 結果與 `v1.0` tag：版本與發布證據。
