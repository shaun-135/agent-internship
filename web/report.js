/* AI 代理人授權等級異動明細表（監理報表）。
 * 資料來自 data.js；核准狀態由主控台以網址參數 approved=E01,E02 帶入，不寫任何檔案。
 * 示範銀行為虛構機構，資料為合成資料；表格格式為自訂，非監理機關規定格式。 */
(() => {
  "use strict";
  const D = window.DEMO_DATA;
  const $ = (s) => document.querySelector(s);
  const sheet = $("#sheet");
  if (!D || !D.cases) { sheet.textContent = "找不到 data.js，請先執行 python3 web/build_data.py。"; return; }

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pct = (x, d = 1) => (x == null ? "－" : (x * 100).toFixed(d) + "%");
  const n3 = (x) => (x == null ? "－" : (x < 0 ? "-" : "") + Math.abs(x).toFixed(3));
  const TL = (t) => D.tasks[t] || t;
  const TYPE = { promotion: "升等", demotion: "降級", sprt_rejected: "判定不合格", sprt_locked: "鎖定", reset: "重置" };
  const STAY = new Set(["sprt_rejected", "sprt_locked"]);
  const SEQS = D.cases.map((r) => r.seq);
  const MIN = Math.min(...SEQS), MAX = Math.max(...SEQS);
  const G = D.config.gates, CU = D.config.cusum, RT = D.config.retest || {};

  const q = new URLSearchParams(location.search);
  const approved = new Set((q.get("approved") || "").split(",").filter(Boolean));
  const state = { from: +q.get("from") || MIN, to: +q.get("to") || MAX, task: q.get("task") || "all" };

  const tasks = [...new Set(D.cases.map((r) => r.task))];
  $("#task").innerHTML += tasks.map((t) => `<option value="${t}">${esc(TL(t))}</option>`).join("");

  function effect(e, upto) {
    if (e.type === "demotion") return "即時生效";
    if (e.type === "sprt_rejected") return `維持，冷卻 ${RT.cooldown ?? "－"} 件`;
    if (e.type === "sprt_locked") return "待主管覆核";
    if (e.type === "reset") return "主管覆核後重置";
    if (approved.has(e.id)) return "已核准";
    // 同一任務線在這次升等之後的第一個事件（任何類型）。有後續事件就不再算待核准：
    // 判不合格／鎖定不改等級，代表引擎已在新等級考核 → 已生效；會改等級的事件 → 由後續異動取代
    const next = D.events.filter((x) => x.task === e.task && x.seq > e.seq && x.seq <= upto)
      .sort((a, b) => a.seq - b.seq)[0];
    if (!next) return "待核准";
    return STAY.has(next.type) ? `未核准・引擎已在 ${e.to} 考核` : "由後續異動取代";
  }

  function basis(e) {
    const row = D.cases.find((r) => r.seq === e.seq);
    if (!row) return ["－", "－"];
    if (e.type === "demotion") return [`S ${n3(row.s)}`, `h ${CU.h}`];
    const g = G[e.from] || G.A0;
    if (e.type === "promotion") return [`Λ ${n3(row.lam)}`, `≥ ${n3(g.upper)}`];
    if (STAY.has(e.type)) return [`Λ ${n3(row.lam)}`, `≤ ${n3(g.lower)}`];
    return ["－", "－"];
  }

  const levelAt = (task, upto) => {
    const rows = D.cases.filter((r) => r.task === task && r.seq <= upto);
    return rows.length ? rows[rows.length - 1].to : "A0";
  };
  const ymd = (d) => `${d.getFullYear() - 1911}/${String(d.getMonth() + 1).padStart(2, "0")}/${String(d.getDate()).padStart(2, "0")}`;

  function render() {
    const { from, to, task } = state;
    const inScope = (x) => x.seq >= from && x.seq <= to && (task === "all" || (x.task ?? x.task_type) === task);
    const evs = D.events.filter(inScope);
    const cases = D.cases.filter(inScope);
    const chain = window.AuditChain ? window.AuditChain.verify(D.events) : null;
    const okOf = (id) => { const r = chain && chain.rows.find((x) => x.id === id); return r ? (r.ok ? "符" : "不符") : "－"; };
    const cnt = (t) => evs.filter((e) => e.type === t).length;
    const waiting = evs.filter((e) => effect(e, to) === "待核准").length;
    const now = new Date();
    const no = `AIG-${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, "0")}${String(now.getDate()).padStart(2, "0")}-${String(from).padStart(3, "0")}${String(to).padStart(3, "0")}`;

    const evRows = evs.map((e, i) => {
      const [v, th] = basis(e);
      return `<tr><td class="c">${i + 1}</td><td class="c">${e.id}</td><td class="r">${e.seq}</td><td>${esc(e.caseId)}</td>
        <td>${esc(TL(e.task))}</td><td class="c">${TYPE[e.type] || e.type}</td><td class="c">${e.from}</td><td class="c">${STAY.has(e.type) ? e.from : e.to}</td>
        <td class="r">${v}</td><td class="r">${th}</td><td>${effect(e, to)}</td><td class="mono">${esc((e.hash || "").slice(0, 8))}</td><td class="c">${okOf(e.id)}</td></tr>`;
    }).join("");

    const tasksIn = task === "all" ? tasks : [task];
    const lineRows = tasksIn.map((t) => {
      const sc = cases.filter((r) => r.task === t && r.sev !== "pending");
      const sv = sc.filter((r) => r.sev === "severe").length;
      const last = cases.filter((r) => r.task === t).slice(-1)[0];
      const st = !last ? "－" : last.status === "locked" ? "鎖定" : last.status === "cooldown" || (last.status === "rejected" && last.cool) ? `冷卻（剩 ${last.cool} 件）`
        : last.to === "A2" ? `S ${n3(last.s)}` : `Λ ${n3(last.lam)}`;
      return `<tr><td>${esc(TL(t))}</td><td class="c">${D.risk ? esc(D.risk.taskRisk[t] || "－") : "－"}</td><td class="c">${levelAt(t, from - 1)}</td><td class="c">${levelAt(t, to)}</td>
        <td class="r">${sc.length}</td><td class="r">${sv}</td><td class="r">${pct(sc.length ? sv / sc.length : null, 2)}</td><td>${st}</td></tr>`;
    }).join("");

    const A = D.audit && D.audit.layer1, L2 = D.audit && D.audit.layer2;
    const k = (x) => (x == null ? "－" : x.toFixed(2));

    sheet.innerHTML = `
      <p class="title">AI 代理人授權等級異動明細表</p>
      <p class="sub">示範銀行　客服回信 AI 代理人</p>
      <table class="head"><tr><td class="k">報表編號</td><td>${no}</td><td class="k">列印日期</td><td>${ymd(now)}</td></tr>
        <tr><td class="k">資料期間</td><td>第 ${from} 件至第 ${to} 件</td><td class="k">任務別</td><td>${task === "all" ? "全部" : esc(TL(task))}</td></tr>
        <tr><td class="k">判定規則</td><td colspan="3">升等 SPRT、降級 CUSUM（參數版本 ${esc(D.meta.preset)}）；升等經主管核准後生效，降級即時生效</td></tr></table>

      <div class="summary">本期授權等級異動 ${cnt("promotion") + cnt("demotion")} 件（升等 ${cnt("promotion")} 件、降級 ${cnt("demotion")} 件），判定不合格 ${cnt("sprt_rejected")} 件、鎖定 ${cnt("sprt_locked")} 件，待核准 ${waiting} 件。
        異動紀錄雜湊鏈驗證：${chain ? (chain.ok ? `通過（${chain.count}／${chain.count} 筆）` : `未通過，自 ${esc(chain.brokenAt)} 起不符`) : "未執行"}。</div>

      <h2>壹、異動明細</h2>
      ${evs.length ? `<table class="ev"><tr><th>序</th><th>事件</th><th>案件序號</th><th>案件編號</th><th>任務</th><th>類別</th><th>原等級</th><th>新等級</th><th>判定值</th><th>門檻</th><th>生效／核准</th><th>雜湊值</th><th>驗證</th></tr>${evRows}</table>`
        : "<p>本期無異動。</p>"}

      <h2>貳、任務線期末狀態</h2>
      <table><tr><th>任務</th><th>風險等級</th><th>期初等級</th><th>期末等級</th><th>評估件數</th><th>嚴重錯誤</th><th>嚴重錯誤率</th><th>統計量</th></tr>${lineRows}</table>

      <h2>參、判定參數</h2>
      <table><tr><th>項目</th><th>方法</th><th>參數</th></tr>
        <tr><td>A0→A1</td><td class="c">SPRT</td><td>p₁ ${pct(G.A0.p1, 0)}，p₀ ${pct(G.A0.p0, 0)}，α＝β＝${pct(G.A0.alpha, 0)}；門檻 ${n3(G.A0.upper)}／${n3(G.A0.lower)}</td></tr>
        <tr><td>A1→A2</td><td class="c">SPRT</td><td>p₁ ${pct(G.A1.p1, 0)}，p₀ ${pct(G.A1.p0, 0)}，α＝β＝${pct(G.A1.alpha, 0)}；門檻 ${n3(G.A1.upper)}／${n3(G.A1.lower)}</td></tr>
        <tr><td>A2→A1</td><td class="c">CUSUM</td><td>p<sub>N</sub> ${pct(CU.p_normal, 0)}，p<sub>B</sub> ${pct(CU.p_bad, 0)}，h ${CU.h}</td></tr>
        <tr><td>判定不合格</td><td class="c">－</td><td>冷卻 ${RT.cooldown ?? "－"} 件後重考，最多 ${RT.max_retakes ?? "不限"} 次，逾次鎖定</td></tr>
        <tr><td>計入範圍</td><td class="c">－</td><td>僅嚴重錯誤計入；評估失敗不計入</td></tr></table>

      <h2>肆、評估員抽驗</h2>
      ${A ? `<table><tr><th>比對</th><th>件數</th><th>一致率</th><th>Kappa（三級）</th><th>Kappa（是否嚴重）</th><th>嚴重錯誤召回／精確</th></tr>
        <tr><td>AI 對埋點答案</td><td class="r">${A.n}</td><td class="r">${pct(A.agree3)}</td><td class="r">${k(A.kappa3)}</td><td class="r">${k(A.kappa2)}</td><td class="r">${pct(A.severe.recall, 0)}／${pct(A.severe.precision, 0)}</td></tr>
        <tr><td>人工盲標對 AI</td>${L2 ? `<td class="r">${L2.labeled}</td><td class="r">${pct(L2.vs_ai.agree3)}</td><td class="r">${k(L2.vs_ai.kappa3)}</td><td class="r">${k(L2.vs_ai.kappa2)}</td><td class="r">${pct(L2.vs_ai.severe.recall, 0)}／${pct(L2.vs_ai.severe.precision, 0)}</td>`
          : '<td colspan="5" class="c">尚未抽驗</td>'}</tr></table>` : "<p>無資料。</p>"}

      <h2>伍、核章</h2>
      <table class="sign"><tr><th>承辦</th><th>覆核</th><th>主管</th></tr><tr><td></td><td></td><td></td></tr></table>

      <div class="foot"><span>示範銀行為虛構機構，本表資料均為合成資料。</span><span>核准欄依主控台本次操作帶入</span></div>`;
    $("#from").value = from; $("#to").value = to; $("#task").value = task;
  }

  $("#apply").onclick = () => {
    const a = Math.max(MIN, +$("#from").value || MIN), b = Math.min(MAX, +$("#to").value || MAX);
    Object.assign(state, { from: Math.min(a, b), to: Math.max(a, b), task: $("#task").value });
    render();
  };
  render();
})();
