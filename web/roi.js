/* 效益（ROI）試算：依各任務線目前的授權等級，估算每月省下的人工工時。
 * 所有參數都是假設值（示意），不是示範銀行或任何真實銀行的數據；案件比例取自合成資料。
 *
 * 每封信的人工分鐘數：
 *   未導入 agent／A0 見習：行員自己撰寫          → writeMin
 *   A1 逐筆覆核：行員覆核 agent 草稿              → reviewMin
 *   A2 抽查：只有抽到的才覆核                     → sampleRate × reviewMin
 * 每月省下工時 = 每月案件數 × Σ_任務 占比 × (writeMin − 該等級分鐘數) ÷ 60
 *
 * 瀏覽器載入後為 window.ROI；node 可用 require() 測試。 */
(function (root) {
  "use strict";

  const DEFAULTS = Object.freeze({
    monthlyCases: 1000, // 每月案件數
    writeMin: 8,        // 人工撰寫一封（分鐘）
    reviewMin: 3,       // 覆核一封草稿（分鐘）
    sampleRate: 0.1,    // A2 抽查率
    hoursPerFte: 160,   // 一位全職人員每月工時
  });

  const num = (v, d) => (Number.isFinite(+v) && +v >= 0 ? +v : d);

  function normalize(p) {
    p = p || {};
    return {
      monthlyCases: num(p.monthlyCases, DEFAULTS.monthlyCases),
      writeMin: num(p.writeMin, DEFAULTS.writeMin),
      reviewMin: num(p.reviewMin, DEFAULTS.reviewMin),
      sampleRate: Math.min(1, num(p.sampleRate, DEFAULTS.sampleRate)),
      hoursPerFte: num(p.hoursPerFte, DEFAULTS.hoursPerFte) || DEFAULTS.hoursPerFte,
    };
  }

  function minutesPerCase(level, p) {
    if (level === "A2") return p.sampleRate * p.reviewMin;
    if (level === "A1") return p.reviewMin;
    return p.writeMin; // A0 或未知等級：當作沒有省時
  }

  /* levels: {task: "A0"|"A1"|"A2"}；counts: {task: 案件數}（換算成占比）；params 見 DEFAULTS。 */
  function compute(levels, counts, params) {
    const p = normalize(params);
    const tasks = Object.keys(counts).filter((t) => counts[t] > 0);
    const total = tasks.reduce((a, t) => a + counts[t], 0);
    const rows = tasks.map((t) => {
      const share = total ? counts[t] / total : 0;
      const cases = p.monthlyCases * share;
      const level = levels[t] || "A0";
      const min = minutesPerCase(level, p);
      return {
        task: t, share, cases, level, minutes: min,
        baselineHours: (cases * p.writeMin) / 60,
        agentHours: (cases * min) / 60,
        savedHours: (cases * (p.writeMin - min)) / 60,
        allA2SavedHours: (cases * (p.writeMin - minutesPerCase("A2", p))) / 60,
      };
    });
    const sum = (k) => rows.reduce((a, r) => a + r[k], 0);
    const baselineHours = sum("baselineHours");
    const savedHours = sum("savedHours");
    const allA2SavedHours = sum("allA2SavedHours");
    return {
      params: p, rows, baselineHours, agentHours: sum("agentHours"), savedHours,
      savedPct: baselineHours ? savedHours / baselineHours : 0,
      fte: savedHours / p.hoursPerFte,
      allA2SavedHours, allA2Fte: allA2SavedHours / p.hoursPerFte,
    };
  }

  const api = { DEFAULTS, normalize, minutesPerCase, compute };
  root.ROI = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
