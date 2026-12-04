# 線 B 工作紀錄：統計引擎、Monte Carlo 驗證與 Dashboard

這份紀錄說明統計引擎（升等 SPRT、降級 CUSUM）、驗證結果、Dashboard 做了什麼、怎麼跑，以及還沒定案的事。給隊友和隊友的 AI 讀，讀完應該能直接接手。

> 全部是合成資料，銀行一律為虛構的「示範銀行」。升降級只由下面的確定性統計規則決定；LLM 只負責錯誤分級與說明文字。

---

## 1. 檔案一覽

| 路徑 | 內容 | 日期 |
|---|---|---|
| `engine/config.py` | 所有參數集中在這裡。`PRESETS` 的 `strict` 為定案，`handoff` 只做模擬對照；`RetestPolicy` 管冷卻與重考 | 12/2、12/3 |
| `engine/sprt.py` | SPRT 單步更新純函式 `step(lam, is_error, params)` | 12/2 |
| `engine/cusum.py` | CUSUM 單步更新純函式 `step(s, is_error, params)` | 12/2 |
| `engine/run.py` | 讀 `cases.json` → 逐筆跑 SPRT / CUSUM → 寫 `timeline.json` | 12/2 |
| `tests/test_sprt.py`、`test_cusum.py`、`test_engine.py` | 22 個 unittest | 12/2 |
| `tests/fixtures/` | `make_fixtures.py` 產生 `cases_basic.json`、`cases_demo.json` | 12/2 |
| `analysis/simulate.py` | Monte Carlo 驗證，直接呼叫 `engine.sprt.step` / `engine.cusum.step` | 12/3 |
| `analysis/plots.py` | 讀 `results.json` 畫兩張 PNG | 12/3 |
| `analysis/results.json` | 模擬結果（seed=20261204） | 12/3 |
| `analysis/figures/cusum_h_tradeoff.png` | h 的誤報 vs 偵測延遲取捨圖 | 12/3 |
| `analysis/figures/sprt_oc_curve.png` | SPRT 升等 OC 曲線 | 12/3 |
| `tests/test_simulate.py` | 5 個測試：同種子同結果、對照規則（本專案設定的比較基準：最近 50 件出現 2 次嚴重錯誤就降級）的解析值、SPRT 設計誤差、h<ln5 的邊界 | 12/3 |
| `analysis/evaluator_audit.py` | 考核 AI 評估員：混淆矩陣、Cohen's κ、嚴重錯誤召回／精確、固定種子抽 20 封盲標（見第 8 節） | 12/3 |
| `tests/test_evaluator_audit.py` | 17 個測試：κ 已知值、抽樣固定且含全部嚴重、抽樣不帶 AI 判定、標註檔不完整或錯值、build 整合 | 12/3 |
| `web/`「評估員考核」頁 | 第 1 層結果、第 2 層結果或「待標註」、20 封盲標卡片、熔斷說明 | 12/3 |
| `engine/merge_eval.py` | 把 `data/eval_results.json` 的 AI 判定合併進 `cases.json` 的 `eval`（保留 `seeded_severity`，加 `eval_source`、`eval_model`）；預設只預覽 | 12/3 |
| `tests/test_merge_eval.py` | 5 個測試：只加欄位、不改輸入、可重複執行、預覽不寫檔 | 12/3 |
| `web/roi.js`、`tests/test_web_roi.py` | 效益試算（見第 9 節）；5 個測試用 node 驗算 | 12/3 |
| `engine/audit_chain.py`、`web/sha256.js`、`tests/test_audit_chain.py` | 稽核紀錄 hash chain（見第 10 節）；9 個測試，含 Python 與 JS hash 一致 | 12/3 |
| `engine/demo_reset.py`、`data/demo_reset_timeline.json` | 鎖定 → 主管覆核 → 重置示範線（見第 11 節） | 12/3 |
| `web/compliance.js`、`tests/test_web_compliance.py` | 合規對照表資料與出處（見第 12 節）；4 個測試 | 12/3 |
| `engine/config.py` 的 `RISK_TIERS`、`tests/test_risk.py` | L1–L4 風險分級（示範假設）與自主等級上限（見第 13 節）；7 個測試 | 12/3 |
| `web/report.html`、`web/report.js`、`tests/test_web_report.py` | 監理報表「AI 代理人授權等級異動明細表」（見第 14 節） | 12/3 |
| `web/app.js` 的 AI 行員履歷頁 | 每條任務線一張履歷卡（見第 15 節） | 12/3 |
| `docs/pitch.pdf`、`docs/pitch.png`、`docs/pitch.html` | 一頁 Pitch 簡報與原始檔（見第 16 節） | 12/3 |

---

## 2. 引擎規則（`engine/run.py`）

先看例子：一個 agent 在 A0 連續 35 件都沒有嚴重錯誤，strict 參數下第 35 件 SPRT 過上門檻，標記升到 A1（等主管核准）。到了 A2 之後，如果短時間內出現 2 次嚴重錯誤，CUSUM 超過 $h$，立即降回 A1。

| 項目 | 規則 |
|---|---|
| 什麼算錯誤 | 只有 `eval.severity == "severe"`；`minor`、`none` 算正常觀測；`pending` 不計入。不認得的值當 `pending` 並印警告 |
| 等級線 | `inquiry`（一般詢問）與 `dispute`（爭議處理）各自獨立 |
| A0、A1 | 跑 SPRT。過上門檻 → 升一級、Λ 歸零（**需主管核准才生效**，引擎只標記）。過下門檻 → 判不合格、留在原等級、Λ 歸零 |
| 判不合格後（12/3 定案） | 冷卻 50 件（`pending` 不算）不計入 SPRT，之後 Λ 從 0 重考。每個等級最多重考 2 次；第 3 次判不合格 → 事件 `sprt_locked`，鎖定在該等級、SPRT 停止累積，**需主管覆核**，重大變更（模型、prompt）後才可重置 |
| A2 | 跑 CUSUM。$S > h$ → **立即**降回 A1，Λ 與 S 歸零 |
| 重大變更重置（12/3） | `process(..., resets=[{seq, task_type, reason}])`：處理該件前把任務線退回 A0，Λ、S、冷卻、重考次數、鎖定全清，事件 `reset`。主線不用，只用在示範線（第 11 節） |
| 稽核 hash chain（12/3） | 每個事件加 `prev_hash`、`hash`（第 10 節）。**不要手動改 timeline.json 的事件**，要改就重跑引擎 |
| 自主等級上限（12/3） | `EngineConfig.max_level` 指定任務線最高等級；到達上限後狀態為 `capped`，不再累積升等證據。主線沒設上限（等於 A2），劇本不變 |
| 事件編號 | `E01`、`E02`…依發生順序，所有事件類型（含 `sprt_locked`）共用同一個流水號 |

### 數學

SPRT（每件的對數概似比，$p_1$ = 合格錯誤率，$p_0$ = 不合格錯誤率）：

$$
\Lambda_n = \Lambda_{n-1} + \begin{cases}\ln(p_1/p_0) & \text{嚴重錯誤}\\ \ln\frac{1-p_1}{1-p_0} & \text{其他}\end{cases},\qquad
\text{升等：}\Lambda_n \ge \ln\tfrac{1-\beta}{\alpha},\quad \text{不合格：}\Lambda_n \le \ln\tfrac{\beta}{1-\alpha}
$$

CUSUM（$p_N$ = 正常錯誤率，$p_B$ = 惡化錯誤率）：

$$
S_n = \max\!\Big(0,\ S_{n-1} + \begin{cases}\ln(p_B/p_N) & \text{嚴重錯誤}\\ \ln\frac{1-p_B}{1-p_N} & \text{其他}\end{cases}\Big),\qquad \text{降級：}S_n > h
$$

### 兩組 preset

| preset | A0→A1 $(p_1, p_0)$ | A1→A2 $(p_1, p_0)$ | $\alpha=\beta$ | CUSUM $(p_N, p_B, h)$ | 無錯升等件數 |
|---|---|---|---|---|---|
| `strict`（**12/3 定案**） | 2% / 10% | 2% / 10% | 5% | 2% / 10% / 2.5 | A0→A1 35 件 |
| `handoff`（不採用，只做模擬對照） | 5% / 25% | 2% / 10% | 5% | 2% / 10% / 2.5 | A0→A1 13 件 |

---

## 3. 怎麼執行

全部在 repo 根目錄執行。模擬只用 Python 標準函式庫；畫圖需要 `matplotlib`（`pip install -r requirements.txt`；沒裝時 `plots.py` 會提示並跳過）。

```bash
python3 -m engine.merge_eval --write
```

```bash
python3 -m engine.run --cases data/cases.json --out data/timeline.json --preset strict
```

```bash
python3 -m unittest discover -s tests -t .
```

```bash
python3 -m analysis.simulate
```

```bash
python3 -m analysis.plots
```

| 指令 | 時間 | 產出 |
|---|---|---|
| `python3 -m analysis.simulate` | 約 40 秒 | `analysis/results.json` + 終端機摘要表 |
| `python3 -m analysis.simulate --quick` | 約 4 秒 | 各 1,000 次，數字較粗，只用來檢查 |
| `python3 -m analysis.plots` | 幾秒 | `analysis/figures/*.png` |
| `python3 -m analysis.evaluator_audit` | 1 秒內 | 終端機印出評估員考核兩層結果 |
| `python3 -m engine.merge_eval` | 1 秒內 | 預覽 AI 判定會改哪些案件；加 `--write` 才寫回 `cases.json`。評估員重跑後要再執行一次，再跑引擎 |
| `python3 -m engine.audit_chain` | 1 秒內 | 驗證 `data/timeline.json` 的 hash chain |
| `python3 -m engine.demo_reset` | 1 秒內 | 產生示範線 `data/demo_reset_timeline.json`，之後重跑 `web/build_data.py` |
| 單元測試 | 約 2 秒 | 110 個測試全部通過（12/3）；JS 相關測試需要 node，沒有會自動跳過 |

固定種子 `SEED = 20261204`，每個實驗有自己的亂數流，所以重跑結果完全一樣，新增實驗也不會改到舊數字。

---

## 4. Monte Carlo 結果（12/3，seed=20261204）

假設：合格 agent 真實嚴重錯誤率 2%，不合格 10%。主要實驗每格 20,000 次，h 掃描每點 10,000 次，OC 曲線每點 4,000 次。± 是 95% 信賴區間半寬。

### 4.1 SPRT 升等

| 關卡 | 合格（2%）升等 | 合格 ASN | 不合格（10%）誤升等 | 不合格 200 件內升等（定案：冷卻＋重考上限） | 改版前的引擎規則：不限重考 | 不合格 200 件內被鎖定 |
|---|---|---|---|---|---|---|
| strict A0→A1 | 97.1% ±0.2 | 54.6 件 | **5.0%** ±0.3 | **10.4%** ±0.4 | 21.1% ±0.6 | 41.5% ±0.7 |
| strict A1→A2 | 97.1% ±0.2 | 54.6 件 | 4.9% ±0.3 | 10.6% ±0.4 | 20.8% ±0.6 | 41.0% ±0.7 |
| handoff A0→A1（5%/25%，不採用） | 99.8% ±0.1 | 15.4 件 | **75.2%** ±0.6 | 97.3% ±0.2 | 99.9% ±0.1 | 1.2% ±0.1 |

- **ASN**：平均幾件做出判定。真實 2% 的 agent 平均 55 件做出判定，不是 35 件；35 件是「完全無錯」的最快路徑。
- 「單次判定」的誤升等率貼近設計值 $\alpha = 5\%$，代表引擎實作正確。
- **含重考**：改版前的引擎規則判不合格後立即 Λ 歸零重來，不合格 agent 在 200 件內有 21% 機率至少升等一次（多次檢定效應）。12/3 定案改成冷卻 50 件、最多重考 2 次後，降到 **10.4%**，另有 41.5% 被鎖定交主管覆核；合格 agent 仍有 99.4% 在 200 件內升等，被鎖定 0.0%。

![SPRT OC 曲線](../analysis/figures/sprt_oc_curve.png)

### 4.2 A2 降級：CUSUM（h=2.5）vs 對照規則（最近 50 件出現 2 次就降級）

| 指標 | CUSUM | 對照規則 |
|---|---|---|
| ARL0：合格 agent 平均幾件誤降級 | **324** ±4 | 129 ±2 |
| 合格 agent 前 50 件內誤降級 | **12.9%** ±0.5 | 27.0% ±0.6 |
| ARL1：不合格 agent 平均幾件被抓到 | 25.3 ±0.3 | 20.0 ±0.2 |
| 不合格 agent 前 50 件內被抓到 | 88.9% ±0.4 | 96.5% ±0.3 |

**關於「對照規則誤報率 8.9%」：** 這個數字是假設真實錯誤率 **1%** 算的：

$$
P(X \ge 2 \mid n=50,\ p=0.01) = 8.9\%,\qquad P(X \ge 2 \mid n=50,\ p=0.02) = 26.4\%
$$

引擎假設合格者是 2%，所以同一前提下要比 26.4%（模擬 27.0%）對 CUSUM 的 12.9%。結論：**CUSUM 把誤降級機率減半、平均誤報間隔拉長 2.5 倍，代價是平均晚 5 件抓到惡化。** 不要拿 8.9% 跟 CUSUM 比，前提不同。

### 4.3 h 的取捨

| h | ARL0（合格） | 50 件內誤報 | ARL1（不合格） |
|---|---|---|---|
| 1.5 | 50 | 63.4% | 10.0 |
| 2.0 | 237 | 17.2% | 22.8 |
| **2.5（目前）** | **331** | **12.7%** | **25.3** |
| 3.0 | 575 | 7.2% | 30.9 |
| 3.5 | 1,113 | 3.0% | 38.5 |
| 4.0 | 1,768 | 1.8% | 43.1 |

$h < \ln(10\%/2\%) = 1.609$ 時一次嚴重錯誤就觸發（$h=1.5$ 的 ARL0 剛好 $= 1/0.02 = 50$）。h 掃描與 4.2 用不同亂數流，所以 h=2.5 的 ARL0 是 331 vs 324，在信賴區間內。

![CUSUM h 取捨](../analysis/figures/cusum_h_tradeoff.png)

---

## 5. Dashboard

### 5.1 主版：靜態網頁（`web/`）

企業主控台風格：深色頂部列、左側導覽、通知列、表格與詳細面板。

| 頁面 | 內容 |
|---|---|
| 總覽 | 本期摘要、任務線狀態表（任務名稱旁有 L 等級標籤；等級、授權方式、嚴重率、Λ 或 S／冷卻中／已鎖定、門檻、自動送出、待辦）、**效益試算**、等級時間軸、Λ 與 S 走勢圖 |
| AI 行員履歷 | 第 15 節 |
| 案件覆核 | 案件表格（搜尋、篩選、分頁）＋ 草稿 vs 行員版逐字比對、AI 判定與理由 |
| 事件與稽核 | 稽核日誌 ＋ **hash chain 完整性與竄改示範** ＋ 報告面板 ＋ **鎖定 → 重置示範線**；右上「匯出監理報表」；升等可按「核准」（不存檔，重新整理就重置） |
| 評估員考核 | 第 8 節 |
| 合規對照 | 第 12 節 |
| 方法與驗證 | SPRT / CUSUM 公式（MathML）、Monte Carlo 摘要表（含新舊重考規則對照）、兩張圖 |
| 參數設定 | 目前 preset 的門檻、**風險分級與 what-if**、判不合格後規則、資料來源 |

```bash
python3 web/build_data.py
```

```bash
python3 -m http.server 8000 --directory web
```

開 http://localhost:8000 。資料用 script 標籤載入 `data.js`（不用 fetch），所以理論上直接雙擊 `web/index.html` 也能開。

**資料更新流程**：`cases.json` 或 `reports.json` 改了 → `python3 web/build_data.py` → commit `web/data.js`。timeline.json 與 cases 對不上時，build_data 會自己呼叫引擎重算。要看 handoff 參數：`python3 web/build_data.py --preset handoff`（此時不帶 reports，因為事件編號可能不同）。

**錄 Demo 影片的操作**（底部播放列）：

| 操作 | 效果 |
|---|---|
| 回到開頭 / Home | 回到第 1 件 |
| 播放 / 空白鍵 | 自動播放；2× 約 20 秒播完 200 件 |
| 下一個事件 / E | 跳到下一次升等、不合格或降級 |
| ← → | 一件一件走 |
| 網址加 `?n=158` | 從第 158 件開始（降級前一刻） |
| 網址加 `?tamper=E04#events` | 直接顯示 hash chain 竄改示範（E04 驗證失敗、之後全部不可信） |

降級那一件會：紅色通知列滑入、畫面邊框閃紅、任務表格那一列閃紅、「自動送出」變「已凍結」、S 圖越過 h 的點閃爍，播放暫停 1.5 秒。升等會跳出「待主管核准｜L 等級需重新評估」提示。

### 5.2 GitHub Pages

1. repo 擁有者到 **Settings → Pages**，把 **Source** 設成 **GitHub Actions**（只要設一次）。
2. 之後每次 push 到 main 且 `web/` 有變動，`.github/workflows/pages.yml` 會自動發布。
3. 網址：`https://shaun-135.github.io/agent-internship/`

### 5.3 備案：Streamlit（`app/`）

```bash
pip install -r requirements.txt
```

```bash
streamlit run app/dashboard.py
```

功能與網頁版相同，另外可在側欄切換資料來源與 preset。修改 `app/*.py` 模組後要重啟 streamlit 才會生效。

---

## 6. 結論

| # | 結論 | 證據 |
|---|---|---|
| 1 | strict 參數的 SPRT 單次判定誤差符合設計（約 5%） | 4.1 表 |
| 2 | **handoff 的 A0→A1（5%/25%）會讓 10% 錯誤率的 agent 有 75% 機率升到 A1** | 4.1 表、OC 曲線 |
| 3 | CUSUM h=2.5 在同一前提下誤降級比對照規則少一半 | 4.2 表 |
| 4 | 判不合格後無限次重考會讓不合格 agent 200 件內升等累積到約 21%；**冷卻 50 件＋最多重考 2 次把它降到約 10%**，合格 agent 幾乎不受影響 | 4.1 表 |
| 5 | 用 AI 評估結果（非埋點）跑引擎，5 個事件與劇本一致：一般詢問第 53 件升 A1、第 107 件升 A2、第 162 件降回 A1；爭議處理第 100 件升 A1、第 112 件判不合格並冷卻到結束 | `data/timeline.json` |
| 6 | 稽核紀錄可驗證：任何一筆事件被改，從那筆開始驗證失敗；瀏覽器與 Python 重算結果一致 | 第 10 節、`tests/test_audit_chain.py` |
| 7 | 鎖定不是死路：重大變更經主管覆核後重置回 A0，從頭累積證據再升等 | 第 11 節示範線 |
| 8 | 風險越高，升等要的證據越多：L1 16 件無錯即升等（不合格者誤升等 29.5%），L2 35 件（5.0%），L3 58 件（0.4%），L4 不得升等 | 第 13 節 |

---

## 7. 定案與尚未定案

### 7.1 已定案（12/3，Brian 與 shaun）

| 問題 | 決定 | 依據 |
|---|---|---|
| A0→A1 用哪組參數 | `strict`（2%/10%，35 件無錯升等，A0→A2 約 70 件） | handoff 會讓 10% 錯誤率的 agent 有 75% 誤升等，strict 只有 5%（4.1 表） |
| 判不合格後 | 冷卻 50 件＋最多重考 2 次，用完鎖定並需主管覆核 | 誤升等 21% → 10%（4.1 表） |
| AI 評估結果放哪裡 | `python3 -m engine.merge_eval --write` 合併進 `cases.json` 的 `eval`（照 contract）；`evaluator/` 不動 | 21 件 minor 改成 none，4 件 severe 不變，事件與劇本一致 |
| 「案件覆核」頁的 AI 判定來源 | 自動解決：`cases.json` 的 `eval` 現在就是 AI 判定 | — |
| 加 ROI 試算、hash chain、模型更新重置 | 三項都做（Brian，21:00 feature freeze 前） | 第 9–11 節 |
| 加合規對照、風險分級、監理報表、AI 行員履歷 | 四項都做；主線兩條任務線對應 L2，E01–E05 不變 | 第 12–15 節 |

### 7.2 尚未定案

| 問題 | 選項 | 目前狀態 |
|---|---|---|
| 簡報引用的對照數字 | 用同一前提：2% 時對照規則 26.4% vs CUSUM 12.9% | 建議不再單獨引用 8.9% |
| h 是否調整 | 2.5（現值）或 3.0（誤報 7%，偵測慢約 6 件） | 維持 2.5 |
| 主管核准要不要存檔 | 不存（現狀）/ 存成 JSON | 暫定不存，Demo 夠用 |
| 評估員熔斷要不要實作 | 只寫說明（現狀）/ 引擎加開關 | 見 8.3，目前只有設計 |
| 線 A 待更新 | `.kiro/steering/product.md` 第七節第 3 點與交接摘要的判不合格規則、A0→A1 參數；`evaluate.py` 的比對改用 `seeded_severity` | 請 shaun 處理 |
| repo 公開 | 12/3 掃描：歷史裡沒有金鑰，`.env` 已在 `.gitignore`；commit 作者信箱會公開；`product.md` 有「華南」字樣 | 由 repo 擁有者（shaun）到 Settings 改成 Public |
| ROI 換算金額 | 只有工時（現狀）/ 加上公開薪資統計換算成金額（需附出處、標示示意） | 未做 |
| 線 A 文件同步（新增） | product.md／交接摘要第四節「重置條件 Demo 只需在簡報說明」→ 已有示範線；第八節 Demo 範圍加入 hash chain、重置示範、ROI | 請 shaun 處理 |
| 影片腳本 | 要不要放約 10 秒 hash chain 竄改示範 | 待 Brian 決定 |
| 線 A 文件同步（合規、分級） | product.md／交接摘要第十節「對應監理」表要和合規對照頁一致；第四節 L(任務, A) 現在有具體的 L1–L4 參數（示範假設） | 請 shaun 處理 |
| 爭議處理是否改列 L3 | 維持 L2（現狀）/ 改列 L3（整個資料期間都留在 A0，劇本會變） | 維持 L2，只在參數頁顯示 what-if |

---

## 8. 評估員考核（12/3）

升降級規則再嚴謹，輸入的「嚴重錯誤」判定也來自 AI 評估員。所以分兩層確認評估員可信：先對埋點答案，再對人工盲標。

### 8.1 第 1 層：AI 對埋點答案

正解為 `cases.json` 的 `seeded_severity`，AI 判定為 `data/eval_results.json`，共 200 件。

| 答案 ＼ AI | none | minor | severe |
|---|---|---|---|
| none（174） | 174 | 0 | 0 |
| minor（22） | **21** | 1 | 0 |
| severe（4） | 0 | 0 | 4 |

| 指標 | 三級 | 只看是否嚴重 |
|---|---|---|
| 一致率 | 89.5%（179/200） | 100% |
| Cohen's κ | **0.30** | **1.00** |
| 嚴重錯誤召回／精確 | | 4/4、4/4 |

$$
\kappa = \frac{p_o - p_e}{1 - p_e},\qquad p_e = \sum_k \frac{n_{k\cdot}\, n_{\cdot k}}{n^2}
$$

**結論**：主要差異是 21 件輕微錯誤（語氣、格式）被 AI 判成無錯，所以三級 κ 只有 0.30；但嚴重錯誤全部抓到、沒有誤判，二元 κ = 1.00。**這就是升降級只看嚴重錯誤的理由**：統計規則只依賴 AI 最可靠的判斷，輕微錯誤的分歧不影響授權。

### 8.2 第 2 層：人工盲標

| 項目 | 內容 |
|---|---|
| 抽樣 | 種子 20261204，依 `seeded_severity` 分層：全部嚴重（4）＋ 8 輕微 ＋ 8 無錯，共 20 封，順序打亂 |
| 盲標 | 網頁只顯示客戶來信、agent 草稿、行員最終版，**不顯示 AI 判定** |
| 流程 | 開 `web/index.html#audit` 標註（進度存瀏覽器 localStorage）→「下載 human_labels.json」→ 放到 `data/` → `python3 web/build_data.py` |
| 檔案格式 | `{"meta": {...}, "labels": [{"id": "C0109", "severity": "minor"}]}`；也接受 `{id: severity}` |
| 計算 | 人工對 AI 的三級與二元一致率、κ、意見不同清單；另附人工對埋點答案作對照 |
| 沒有標註檔 | 頁面顯示「待標註」（12/3 狀態：尚未標註） |

### 8.3 評估員熔斷（只有設計，尚未實作）

| 情況 | 升等（SPRT） | 降級（CUSUM） |
|---|---|---|
| 通過考核 | 照常 | 照常 |
| 人工對 AI 二元 κ < 0.6，或人工判嚴重而 AI 漏判 ≥ 1 件 | **暫停** | 照常，仍立即生效 |

理由：AI 漏判嚴重錯誤會讓 Λ 往升等方向偏，是危險方向；AI 多判嚴重只會讓降級更早，偏保守，所以降級保留。做法是每期（例如每 200 件）重抽 20 封盲標；0.6 是 κ「高度一致」的下限，屬於可調參數。

---

## 9. 效益試算（ROI，12/3）

先看例子：預設值下播到第 130 件，一般詢問以 A1、爭議處理以 A0 計算（兩條線的升等都還在等主管核准），每月省 54 小時，是全人工 133 小時的 40.6%；兩條線都升到 A2 時，上限是 128 小時。

$$
\text{每月省下工時} = N \sum_{t} w_t \cdot \frac{m_{\text{寫}} - m(L_t)}{60},\qquad
m(L) = \begin{cases} m_{\text{寫}} & L = \text{A0} \\ m_{\text{審}} & L = \text{A1} \\ r \cdot m_{\text{審}} & L = \text{A2} \end{cases}
$$

| 參數 | 預設（**假設值**，畫面可改） |
|---|---|
| $N$ 每月案件數 | 1,000 |
| $m_{\text{寫}}$ 人工撰寫一封 | 8 分鐘 |
| $m_{\text{審}}$ 覆核一封草稿 | 3 分鐘 |
| $r$ A2 抽查率 | 10% |
| $w_t$ 任務占比 | 取自合成資料（一般詢問 65%、爭議處理 35%） |
| 全職人力換算 | 每人每月 160 小時 |

- $L_t$ 用「生效中」的等級：升等**待主管核准**的任務線仍以原等級計算。
- 只算工時，不換算金額；要換算金額，需引用公開薪資統計並附出處（見 7.2）。
- 畫面與程式都註明：不是示範銀行或任何真實銀行的數據。

---

## 10. 稽核紀錄 hash chain（12/3）

先看例子：把 E04 的說明文字改一個字，E04 重算出來的 hash 就對不上；E05 的 `prev_hash` 指向原本 E04 的 hash，所以 E05 也不可信。就算竄改者把 E04 的 hash 一起重算，E05 一樣斷鏈。

$$
h_i = \operatorname{SHA256}\big(\text{canonical}(\{\text{id}, \text{seq}, \text{case\_id}, \text{task\_type}, \text{type}, \text{level\_before}, \text{level\_after}, \text{note}, \text{prev\_hash} = h_{i-1}\})\big),\qquad h_0 = 0^{64}
$$

| 項目 | 內容 |
|---|---|
| 產生 | 引擎 `process()` 結束時呼叫 `audit_chain.chain()`，每個 event 加 `prev_hash`、`hash` |
| canonical | key 排序、無空白、不轉義中文的 JSON；Python 與 `web/sha256.js` 規則相同（測試保證一致） |
| 驗證 | 終端機 `python3 -m engine.audit_chain`；網頁「事件與稽核」頁用純 JS 重算，顯示「紀錄完整、未被竄改」 |
| 竄改示範 | 「模擬竄改」按鈕或網址 `?tamper=E04#events`；只改瀏覽器記憶體，不動檔案 |
| 限制 | 只防「事後改紀錄」；不防整條鏈連同 `data.js` 一起重算。正式環境要把最後一筆 hash 定期存到外部（例如寫入不可改的儲存或簽章），Demo 只在簡報說明 |

---

## 11. 鎖定 → 主管覆核 → 重置示範線（12/3）

主線劇本沒有鎖定，所以另做一條示範線，不影響 E01–E05 與 `reports.json`。

| 序號 | 事件 | 內容 |
|---|---|---|
| 35 | D01 升等 | 35 件無錯，A0 → A1 |
| 37 | D02 判不合格 | A1 開頭連錯 2 次，冷卻 50 件（第 1/2 次重考） |
| 89 | D03 判不合格 | 冷卻後重考又連錯 2 次（第 2/2 次） |
| 141 | D04 鎖定 | 第 3 次判不合格，重考用完，鎖定在 A1，SPRT 停止累積 |
| 142–161 | — | 鎖定期間 20 件不計入 |
| 162 | D05 重置 | 「模型更新 v1 → v2（修正爭議款處理期限的 prompt 與知識庫）」，主管覆核後退回 A0，全部歸零 |
| 196 | D06 升等 | 重置後 35 件無錯，重新升 A1 |

- 爭議處理的合成序列 196 件，只有 severity、沒有信件內容；`case_id` 為 `R001`…，事件編號前綴 `D`，自成一條 hash chain。
- 產生：`python3 -m engine.demo_reset` → `data/demo_reset_timeline.json` → `python3 web/build_data.py`。
- 網頁：「事件與稽核」頁最下方，等級時間軸（鎖定期間紅線、重置紫色▼）＋事件表。
- 格式見 `docs/contract.md` 2b 節。

---

## 12. 合規對照（12/3）

先看例子：AI 指引第二章把人類監督分成人在指揮（HIC）、人在迴圈內（HITL）、人在迴圈上（HOTL）。對到我們的設計：A0、A1 每封都由行員決定（HITL），A2 自動送出、異常才接管（HOTL），主管核准、鎖定覆核與重置（HIC）。

| 文件 | 出處 | 列數 |
|---|---|---|
| 《金融業運用人工智慧(AI)指引》，金管會，113 年 6 月 | 全文 PDF（壽險公會法規資料庫轉載） | 9：總則「以風險為基礎落實」「風險評估考量因素」、第一章到第六章 |
| 《金融業運用代理 AI 安全諮詢文件》，金管會，2026/10/13 徵詢意見 | 金管會新聞稿（內附 PDF） | 6：4.1–4.2 L1–L4、4.3 上線基準、4.4 重評、3.1 責任分工、3.6 監控與稽核、五大目標 |

- 章節名稱照原文；要點是摘要改寫。
- 對應程度：10 列有對應機制、4 列部分呼應、1 列（第六章 永續發展）本 Demo 未涵蓋。
- 措辭只用「對應」「呼應」，頁首寫明「示意對照，不代表符合或通過任何監理要求」。測試會擋「已符合」「已通過」「華南」。
- 代理 AI 文件是諮詢文件，可能再修訂。
- 資料在 `web/compliance.js`，改內容只要改這個檔。

---

## 13. 風險分級（12/3，示範假設）

參考代理 AI 諮詢文件第四章：以應用場景為單位，依資料敏感度、動作影響、能力邊界／可擴散性分 L1–L4（文件本身標示為「示意」），就高不就低，自動化程度變更時重新分級。我們把等級對應到 SPRT 參數與自主等級上限：

| 等級 | p₁ / p₀ | α = β | 無錯升等件數 | 上限 | 合格者升等 | 不合格者誤升等 |
|---|---|---|---|---|---|---|
| L1 低 | 2% / 15% | 10% | 16 | A2 | 95.8% | 29.5% |
| **L2 中低（主線）** | 2% / 10% | 5% | 35 | A2 | 97.0% | 5.0% |
| L3 中高 | 2% / 8% | 2.5% | 58 | A1 | 98.5% | 0.4% |
| L4 高 | 2% / 6% | 1% | — | A0 | — | — |

- 模擬：每級 20,000 次，合格者真實錯誤率 2%、不合格者 10%，單次判定（`analysis/results.json` 的 `risk_tiers`）。
- 主線兩條任務線都對應 L2（L2 參數＝strict），E01–E05 不變。
- what-if（只顯示，不改主線）：一般詢問改列 L3 → 第 88 件才升 A1，最高只到 A1；爭議處理改列 L3 → 整個資料期間都留在 A0。
- 程式：`RISK_TIERS`、`TASK_RISK`、`config_with_tier()` 在 `engine/config.py`。**這些數字是示範假設，不是監理規定。**

---

## 14. 監理報表（12/3）

「事件與稽核」頁右上按「匯出監理報表」，開新分頁 `web/report.html`；按「列印／另存 PDF」存檔。

| 項目 | 內容 |
|---|---|
| 表頭 | 報表名稱「AI 代理人授權等級異動明細表」、報表編號、列印日期（民國年）、資料期間、任務別、判定規則 |
| 摘要 | 一句話：本期異動件數、判定不合格／鎖定、待核准、雜湊鏈驗證結果 |
| 壹、異動明細 | 事件、案件、類別、原／新等級、判定值與門檻、生效／核准、雜湊值前 8 碼、驗證 |
| 貳–肆 | 任務線期末狀態（含 L 等級）、判定參數、評估員抽驗 |
| 伍、核章 | 承辦／覆核／主管 |

- 期間預設第 1 件到目前播放位置，報表頁可以改期間和任務。
- 主控台按過的核准會用網址參數 `approved=E02` 帶過來，不寫任何檔案。
- 風格是黑白表單（細明體、實線表格），免責只留頁尾一行。12/3 第一版太像 AI 產生的文件，已改版。
- 不加任何新相依；網址也可以直接帶 `?from=1&to=120&task=inquiry`。

---

## 15. AI 行員履歷（12/3）

左側導覽「AI 行員履歷」，每條任務線一張卡（一般詢問 AGT-INQ-01、爭議處理 AGT-DSP-01），跟著播放位置變化。

| 區塊 | 內容 |
|---|---|
| 表頭 | 任務、編號、風險等級、授權方式、目前等級（待核准時另外標示） |
| 數字 | 在職件數、嚴重錯誤（件數與比例）、輕微錯誤、評估失敗、目前狀態（Λ、S、冷卻剩幾件或鎖定） |
| 經歷 | 到職與每個事件，可以點進稽核頁 |
| 最近的嚴重錯誤 | 最近 3 件：序號、案件（可以點進案件頁）、類別、說明 |

---

## 16. 提交物（12/3）

| 項目 | 檔案 | 說明 |
|---|---|---|
| 一頁橫式 PDF | `docs/pitch.pdf`（縮圖 `docs/pitch.png`，原始檔 `docs/pitch.html`） | 現場 1 分鐘 Pitch 投影用。四欄：問題 → 制度 → 數字 → 可信；三個大數字 75%→5%、25 件、54 小時／月 |
| README | `README.md` | 動機、制度、技術細節（流程、公式、設計理由）、主要數字、執行方式、頁面說明、目錄 |
| 3 分鐘影片 | 腳本草稿在專案討論串 | 3 分鐘內，上傳 Loom 或 YouTube 並開「知道連結者可檢視」 |

PDF 原始檔是一頁 HTML，用 Chromium 輸出成 A4 橫式；要改字就改 `docs/pitch.html` 再重新輸出（瀏覽器列印 → 另存 PDF，紙張 A4 橫式、邊界無、勾選背景圖形）。主辦單位規定：繳交連結 12/4 12:00 報到時發，17:30 截止。
