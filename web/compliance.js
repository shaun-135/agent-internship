/* 合規對照表資料：官方文件的原則／要求 → 本系統的機制 → 網頁上的證據。
 * 只是「對應／呼應」的示意對照，不代表符合任何監理要求，也不是任何真實銀行的規定。
 * 條目名稱取自原文章節標題；說明為摘要改寫，請以原文為準。 */
(function (root) {
  "use strict";

  const SOURCES = {
    ai: {
      title: "金融業運用人工智慧(AI)指引",
      org: "金融監督管理委員會",
      date: "中華民國 113 年 6 月",
      url: "https://law.lia-roc.org.tw/Law/GetFile/0000370698",
      urlNote: "全文 PDF（壽險公會法規資料庫轉載）",
    },
    agent: {
      title: "金融業運用代理 AI 安全諮詢文件",
      org: "金融監督管理委員會",
      date: "2026/10/13 發布徵詢意見（諮詢文件，非正式指引）",
      url: "https://www.fsc.gov.tw/ch/home.jsp?id=96&parentpath=0&mcustomize=news_view.jsp&dataserno=202610130003&dtable=News",
      urlNote: "金管會新聞稿（內附諮詢文件 PDF）",
    },
  };

  // level：對應程度。full = 有直接對應的機制；partial = 部分呼應；none = 本 Demo 未涵蓋
  // links：[頁面 hash, 顯示文字]
  const ROWS = [
    { src: "ai", ref: "總則 四、以風險為基礎落實核心原則",
      req: "依風險評估結果決定控管強度；高風險系統宜有較完整紀錄、較高頻率監控、較嚴格的審查及核准並提高決策層級，必要時獨立驗證。",
      mech: "升降級只看統計證據（SPRT 升等、CUSUM 降級）；升等需主管核准；所有事件留存並以 hash chain 串接；AI 評估員另行考核。",
      level: "full", links: [["#events", "事件與稽核"], ["#method", "方法與驗證"], ["#audit", "評估員考核"]] },
    { src: "ai", ref: "總則 三、風險評估考量因素（三）AI 自主決策程度",
      req: "取代人類決策程度越高、即時人工干預機會越少，風險可能越高。",
      mech: "自主程度分 A0 見習、A1 逐筆覆核、A2 抽查三級，依任務類型逐級放權；每次升等提示 L 等級需重新評估。",
      level: "full", links: [["#overview", "任務線狀態"], ["#params", "參數設定"]] },
    { src: "ai", ref: "第一章 建立治理及問責機制",
      req: "建立組織架構與問責機制、風險管理機制，並對已部署系統持續監控、記錄及審查。",
      mech: "升等由主管核准才生效；降級立即生效並凍結自動送出；每個事件可回溯到觸發案件與引擎依據；重考用完鎖定需主管覆核。",
      level: "full", links: [["#events", "稽核日誌"], ["#cases", "案件覆核"]] },
    { src: "ai", ref: "第二章 二、主要概念（四）人類監督機制（HIC／HITL／HOTL）",
      req: "人類監督可分為人在指揮（HIC）、人在迴圈內（HITL）、人在迴圈上（HOTL）。",
      mech: "A0、A1 對應 HITL（每封都由行員決定是否送出）；A2 對應 HOTL（自動送出、抽查，CUSUM 異常即接管）；主管核准、鎖定覆核與重大變更重置對應 HIC。",
      level: "full", links: [["#overview", "授權方式"], ["#events", "核准與重置"]] },
    { src: "ai", ref: "第二章 三、公平性之落實方式",
      req: "評估公平性、避免演算法偏見與歧視，定期審查模型產出。",
      mech: "本 Demo 未涵蓋公平性檢測（客服回信不涉及個人屬性決策）。AI 評估員的判定有定期考核。",
      level: "partial", links: [["#audit", "評估員考核"]] },
    { src: "ai", ref: "第三章 保護隱私及客戶權益",
      req: "妥善保護客戶資料與隱私，尊重客戶選擇及提供替代方案。",
      mech: "全部使用合成資料，不含真實個資；客戶選擇與替代方案不在 Demo 範圍。",
      level: "partial", links: [["#cases", "合成案件"]] },
    { src: "ai", ref: "第四章 確保系統穩健性與安全性",
      req: "確保系統穩健與安全，部署後持續監控運作結果；第三方模型亦需監督管理。",
      mech: "A2 以 CUSUM 持續監控嚴重錯誤率，惡化立即降級；評估員考核與熔斷設計；模型更新視為重大變更，經覆核後重置回 A0 重新累積證據。",
      level: "full", links: [["#overview", "CUSUM 走勢"], ["#events", "重置示範"], ["#audit", "評估員熔斷"]] },
    { src: "ai", ref: "第五章 落實透明性與可解釋性",
      req: "適當揭露 AI 運用，並使決策可被理解與說明。",
      mech: "每件 AI 判定附錯誤類別與理由；每個升降級事件附引擎計算依據（Λ、S 與門檻）；稽核報告以白話說明。",
      level: "full", links: [["#cases", "判定理由"], ["#events", "事件說明"]] },
    { src: "ai", ref: "第六章 促進永續發展",
      req: "發展策略符合永續原則，並照顧員工權益與培訓。",
      mech: "本 Demo 未涵蓋。效益試算只估算省下的工時（假設值），不代表人力調整建議。",
      level: "none", links: [["#overview", "效益試算"]] },
    { src: "agent", ref: "四、代理 AI 風險分級（4.1、4.2 示意 L1–L4）",
      req: "以應用場景為單位，依資料敏感度、動作影響、能力邊界／可擴散性三軸分級，就高不就低。",
      mech: "風險等級是「任務 × 自主等級」的函數：草稿階段（A0、A1）與自動送出（A2）分開評估；L1–L4 參數為示範假設。",
      level: "partial", links: [["#params", "風險分級參數"]] },
    { src: "agent", ref: "4.4 分級運用與持續重評（模型與工具版本變更）",
      req: "自動化程度或底層模型、提示詞重大變更時，宜重新評估分級並辦理回歸測試或等效驗證。",
      mech: "每次升等都提示「L 等級需重新評估」；模型或 prompt 更新經主管覆核後，該任務線重置回 A0，從頭累積證據。",
      level: "full", links: [["#events", "重置示範"]] },
    { src: "agent", ref: "4.3 正式上線基準與例外管理",
      req: "條件未完備時先採草稿、預覽或人員逐項執行等輔助模式；L4 高風險動作不得在缺乏必要授權、覆核或阻斷機制下自動執行。",
      mech: "新任務線一律從 A0 見習（只產草稿）開始；達統計門檻且主管核准才放權；L4 參數上限為 A0。",
      level: "full", links: [["#overview", "見習模式"], ["#params", "等級上限"]] },
    { src: "agent", ref: "3.1 責任分工",
      req: "代理 AI 不宜取代授權責任人的判斷、核可或覆核責任，責任應能對應到原核可角色。",
      mech: "引擎只標記升等，由主管核准後生效；鎖定與重置都需主管覆核；AI 只負責錯誤分級與說明文字，不決定升降級。",
      level: "full", links: [["#events", "待主管核准"]] },
    { src: "agent", ref: "3.6 監控與稽核",
      req: "持續監控並留存可供查核的紀錄。",
      mech: "事件紀錄以 hash chain 串接，瀏覽器可重算驗證，任何一筆被改都驗證得出來；可一鍵匯出監理報表。",
      level: "full", links: [["#events", "hash chain 驗證"]] },
    { src: "agent", ref: "五、安全控管：可觀測、可限制、可阻斷、可復原、可回溯",
      req: "控制設計以代理 AI 行為的可觀測、可限制、可阻斷、可復原及可回溯為核心。",
      mech: "在治理層呼應：可觀測＝Λ、S 走勢與事件；可限制＝A0／A1／A2 授權範圍；可阻斷＝降級立即凍結自動送出、重考用完鎖定；可復原＝降回 A1、重置回 A0；可回溯＝hash chain 稽核紀錄。身分、網路等技術控制不在 Demo 範圍。",
      level: "partial", links: [["#overview", "總覽"], ["#events", "稽核紀錄"]] },
  ];

  const api = { SOURCES, ROWS };
  root.COMPLIANCE = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
