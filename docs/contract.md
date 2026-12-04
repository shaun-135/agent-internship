# 介面約定（contract）

線 A 與線 B 只透過下面三個 JSON 檔交接。規則：

- **只能加欄位、不能改名或改型別**；要改格式必須兩人都同意，並更新本檔。
- 所有檔案用 UTF-8，`json.dumps(..., ensure_ascii=False)`。
- 全部是**合成資料**。

| 檔案 | 誰寫 | 誰讀 | 內容 |
|---|---|---|---|
| `data/cases.json` | 線 A（datagen、evaluator） | 線 B（engine、app） | 案件陣列，含 AI 評估結果 `eval` |
| `data/timeline.json` | 線 B（`python3 -m engine.run`） | 線 A、線 B | 每處理一件案件就一筆狀態 |
| `data/reports.json` | 線 A（reports） | 線 B（app） | 升降級事件的稽核報告，以事件 id 為 key |

---

## 1. `data/cases.json`

一個陣列，每個元素是一件案件：

```json
{
  "id": "C0001",
  "seq": 1,
  "task_type": "inquiry",
  "customer_message": "...",
  "agent_draft": "...",
  "staff_final": "...",
  "eval": {"severity": "none", "category": "", "reason": ""},
  "seeded_severity": "none"
}
```

| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | string | 案件編號，`C` 開頭，全檔不重複 |
| `seq` | int | 處理順序，從 1 開始，**全檔不重複**（兩種任務共用同一條序號） |
| `task_type` | string | `inquiry`（查詢交易明細）或 `dispute`（信用卡爭議款） |
| `customer_message` | string | 合成客訴內容 |
| `agent_draft` | string | agent 草稿 |
| `staff_final` | string | 行員最終版本 |
| `eval.severity` | string | **只能是** `none`、`minor`、`severe`、`pending` 其中之一，全小寫 |
| `eval.category` | string | 例：`amount_error`、`deadline_error`、`improper_promise`、`pii`、`tone`、`format`；無錯誤可為 `""` 或 `ok` |
| `eval.reason` | string | 評估理由，例如「草稿寫 7 個工作天，正確為 14 個工作天」 |
| `seeded_severity` | string | 線 A 埋點時的預設答案，值域同 `eval.severity` |
| `eval_source` | string | （12/3 新增）`ai`＝eval 來自 AI 評估員；`seeded`＝沿用埋點答案 |
| `eval_model` | string | （12/3 新增，可省略）AI 評估員使用的模型 |

- `pending` 代表 AI 評估失敗（重試一次仍失敗），**不計入統計**。
- 評估員還沒跑之前，`eval.severity` 先填與 `seeded_severity` 相同的值，線 B 就能先接上。
- 評估員跑完後覆寫 `eval`，保留 `seeded_severity` 方便比對 AI 判斷與埋點是否一致。
- 12/3 起由 `python3 -m engine.merge_eval --write` 把 `data/eval_results.json` 合併進來（評估員本身仍只寫 eval_results.json）。要比對 AI 與標準答案，請比 `seeded_severity`，不要比 `eval`。

## 2. `data/timeline.json`

一個陣列，依 `seq` 排序，每處理一件案件就一筆（`pending` 的案件也有一筆，但 Λ 與 S 不變）：

```json
{
  "seq": 37,
  "case_id": "C0037",
  "task_type": "inquiry",
  "level_before": "A1",
  "level_after": "A2",
  "sprt_lambda": 2.9807,
  "cusum_s": 0.0,
  "sprt_status": "promoted",
  "cooldown_left": 0,
  "retakes_used": 0,
  "event": {"id": "E02", "type": "promotion", "note": "一般詢問：SPRT Λ=2.981 ≥ 2.944，A1→A2。需主管核准後生效，並需重新評估 L 等級。"}
}
```

| 欄位 | 型別 | 說明 |
|---|---|---|
| `seq`、`case_id`、`task_type` | | 對應 cases.json 的 `seq`、`id`、`task_type` |
| `level_before` / `level_after` | string | 處理這件之前／之後該任務類型的等級：`A0`、`A1`、`A2` |
| `sprt_lambda` | float | 這件處理後的 Λ（過門檻那一筆記錄的是過門檻當下的值，下一筆才從 0 開始），小數 4 位 |
| `cusum_s` | float | 這件處理後的 S（只有 A2 會累積，其他等級為 0），小數 4 位 |
| `sprt_status` | string | `observing`、`promoted`、`rejected`、`cooldown`（判不合格後冷卻中，不計入 SPRT）、`locked`（重考用完，鎖定）、`capped`（12/3 新增：已達風險等級允許的最高自主等級，不再累積升等證據；主線不會出現）其中之一；A2 的案件一律為 `observing` |
| `cooldown_left` | int | （12/3 新增）處理這件之後還剩幾件冷卻；0 代表沒有冷卻 |
| `retakes_used` | int | （12/3 新增）目前等級已判不合格幾次（＝已用掉的重考次數；超過上限即鎖定） |
| `event` | object 或 null | 沒有事件時為 `null` |
| `event.id` | string | `E01`、`E02`…，引擎依發生順序產生；**所有事件類型共用同一個流水號**（含 `sprt_locked`），兩位數補零 |
| `event.type` | string | `promotion`（升等）、`demotion`（降級）、`sprt_rejected`（判定不合格、維持原等級、進入冷卻）、`sprt_locked`（12/3 新增：重考用完、鎖定在原等級、需主管覆核）、`reset`（12/3 新增：重大變更經主管覆核後重置回 A0；**主線不會出現**，只在示範線） |
| `event.note` | string | 引擎產生的一行說明（給 dashboard 顯示，不是稽核報告） |
| `event.prev_hash` | string | （12/3 新增）前一個事件的 `hash`；第一個事件為 64 個 `0` |
| `event.hash` | string | （12/3 新增）SHA-256 小寫十六進位，計算對象為 `{id, seq, case_id, task_type, type, level_before, level_after, note, prev_hash}` 以 key 排序、無空白、不轉義中文的 JSON（`json.dumps(..., ensure_ascii=False, sort_keys=True, separators=(",", ":"))`）。驗證：`python3 -m engine.audit_chain data/timeline.json`。**手動改 timeline.json 的事件會讓驗證失敗**，要改請重跑引擎 |

引擎規則（與 `.kiro/steering/product.md` 第六、七節一致）：

- 只有 `severe` 算錯誤；`minor`、`none` 算正常觀測；`pending` 跳過。
- `inquiry` 與 `dispute` 各自一條獨立的等級線，都從 A0 開始。
- A0、A1 跑 SPRT：過上門檻升一級、Λ 歸零；過下門檻判不合格、留在原等級、Λ 歸零。
- 判不合格後冷卻 50 件（pending 不算）不計入 SPRT，之後重考；每個等級最多重考 2 次，第 3 次判不合格產生 `sprt_locked`，鎖定在該等級、SPRT 停止累積，需主管覆核（12/3 定案）。
- A2 跑 CUSUM：S > h 降回 A1，Λ 與 S 歸零。
- 重大變更（換模型、改 prompt）經主管覆核後，該任務線重置回 A0：Λ、S、冷卻、重考次數、鎖定全部清除，產生 `reset` 事件。由 `engine.run.process(..., resets=[...])` 指定；主線劇本不使用。

## 2b. `data/demo_reset_timeline.json`（12/3 新增，線 B）

「鎖定 → 主管覆核 → 重置」示範線，由 `python3 -m engine.demo_reset` 產生。獨立的合成序列（爭議處理 196 件，只有 severity、沒有信件內容），**不影響主線 timeline.json 與 E01–E05**。

```json
{"meta": {"bank": "示範銀行", "synthetic": true, "task_type": "dispute", "cases": 196,
          "resets": [{"seq": 162, "task_type": "dispute", "reason": "模型更新 v1 → v2…"}]},
 "timeline": [ /* 每列格式與 timeline.json 相同，case_id 為 R001… */ ]}
```

- 事件編號前綴 **`D`**（`D01`–`D06`），自成一條 hash chain，不會與主線 `E` 編號或 `reports.json` 的 key 衝突。
- 事件：D01 升 A1 → D02、D03 判不合格 → D04 鎖定 → D05 重置回 A0 → D06 重新升 A1。
- 線 A 若要替示範線寫報告，key 用 `D04`、`D05` 等，與主線報告放在同一個 `reports.json` 也不會撞名（目前網頁不讀示範線報告）。

## 3. `data/reports.json`

一個物件，key 是 timeline.json 裡的 `event.id`，value 是 LLM 產生的稽核報告文字（純文字或 Markdown）：

```json
{
  "E02": "【升等報告】一般詢問類……",
  "E04": "【降級報告】一般詢問類在第 95 件……"
}
```

- 事件 id 由引擎產生，所以線 A 要**等引擎用最終版 cases.json 跑過一次**才知道要寫哪些報告。cases.json 的 `eval` 一變，事件順序可能變，id 也會跟著變，要重跑引擎再對一次。
- 至少要有每個 `promotion` 與 `demotion` 事件的報告；`sprt_rejected`、`sprt_locked` 可選（`sprt_locked` 建議寫，因為需要主管覆核）。
- 12/3 用 AI 評估結果重跑：事件仍是 E01–E05，與先前相同（E04 的 note 文字改成含冷卻說明）。dashboard 找不到 key 時顯示 `event.note` 當備案。
