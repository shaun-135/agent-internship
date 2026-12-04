/* AI 代理人治理｜示範銀行（靜態版）
 * 資料來自 data.js（python3 web/build_data.py 產生）。原生 JS，圖表為手繪 SVG。
 * 全部為合成資料；「示範銀行」為虛構銀行。 */
(() => {
  "use strict";

  const D = window.DEMO_DATA;
  if (!D || !D.cases || !D.cases.length) {
    document.querySelector("main").innerHTML =
      '<div class="container"><div class="container-body">找不到資料。請先在 repo 根目錄執行 <code>python3 web/build_data.py</code>。</div></div>';
    return;
  }

  // ---------- 常數與工具 ----------
  const CASES = D.cases;
  const MIN = CASES[0].seq;
  const MAX = CASES[CASES.length - 1].seq;
  const ORDER = ["inquiry", "dispute"];
  const TASKS = ORDER.filter((t) => CASES.some((r) => r.task === t))
    .concat([...new Set(CASES.map((r) => r.task))].filter((t) => !ORDER.includes(t)));
  const TL = (t) => D.tasks[t] || t;
  const COLOR = { inquiry: "#0a6ebd", dispute: "#0b7a75", success: "#1d7f3a", error: "#c4271c",
                  stopped: "#6b7280", cusum: "#33465c" };
  const taskColor = (t) => COLOR[t] || "#33465c";
  const LEVEL = {
    A0: { name: "見習", mode: "只產草稿，行員改寫後送出", status: "stopped" },
    A1: { name: "逐筆覆核", mode: "行員逐筆核准後送出", status: "info" },
    A2: { name: "抽查", mode: "自動送出，事後抽查", status: "success" },
  };
  const EV = { promotion: "升等", demotion: "降級", sprt_rejected: "判定不合格", sprt_locked: "重考用完・鎖定",
               reset: "重大變更・重置" };
  const STAY = new Set(["sprt_rejected", "sprt_locked"]);  // 不改變等級的事件
  const SEV = { severe: ["嚴重", "error"], minor: ["輕微", "warning"], none: ["無錯誤", "success"],
                pending: ["評估失敗", "stopped"] };
  const G = D.config.gates, CU = D.config.cusum;
  const RT = D.config.retest || { cooldown: 0, max_retakes: null };
  const PAGE_SIZE = 15;

  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pct = (x, d = 1) => (x * 100).toFixed(d) + "%";
  const fmt = (x, d = 2) => (x < 0 ? "−" : "") + Math.abs(x).toFixed(d);
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

  const ICON = {
    success: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2"><circle cx="8" cy="8" r="6.5"/><path d="M5 8.2l2 2 4-4.2"/></svg>',
    error: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2"><circle cx="8" cy="8" r="6.5"/><path d="M5.5 5.5l5 5M10.5 5.5l-5 5"/></svg>',
    warning: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M8 1.8L15 14H1z"/><path d="M8 6.5v3.5M8 11.8v.4"/></svg>',
    info: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2"><circle cx="8" cy="8" r="6.5"/><path d="M8 7.2v4M8 4.6v.4"/></svg>',
    stopped: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2"><circle cx="8" cy="8" r="6.5"/><path d="M5 8h6"/></svg>',
    pending: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2"><circle cx="8" cy="8" r="6.5"/><path d="M8 4.5V8l2.5 1.5"/></svg>',
  };
  const status = (type, text) => `<span class="status ${type}">${ICON[type] || ""}<span>${text}</span></span>`;

  // ---------- 狀態 ----------
  const state = {
    n: MAX, page: "overview", playing: false, timer: null, speed: 2, holdUntil: 0,
    approved: new Set(), dismissed: new Set(), fresh: null, flashTask: null, pulse: null,
    selCase: null, selEvent: null, casePage: 0,
    filters: { q: "", task: "all", sev: "all", changed: false },
    roi: window.ROI ? { ...window.ROI.DEFAULTS } : null,
    tampered: null,  // 竄改示範：被改的事件 id（只改瀏覽器記憶體，不動檔案）
  };

  // ---------- 衍生資料 ----------
  const rowsUpto = (n) => CASES.filter((r) => r.seq <= n);
  const eventsUpto = (n) => D.events.filter((e) => e.seq <= n);
  const evById = (id) => D.events.find((e) => e.id === id);

  function lastLevelEvent(evs) {
    const last = {};
    for (const e of evs) if (!STAY.has(e.type)) last[e.task] = e;
    return last;
  }
  // 同一任務線最後一個事件（任何類型，含判不合格）。升等之後只要還有事件，代表引擎已在新等級考核，視為已生效
  function lastEvent(evs) {
    const last = {};
    for (const e of evs) last[e.task] = e;
    return last;
  }
  const pendingPromos = (evs) => Object.values(lastEvent(evs))
    .filter((e) => e.type === "promotion" && !state.approved.has(e.id));
  function frozenBy(evs) {
    const out = {};
    for (const [t, e] of Object.entries(lastLevelEvent(evs))) if (e.type === "demotion") out[t] = e;
    return out;
  }
  const isCurrentPromo = (e, evs) => lastEvent(evs)[e.task]?.id === e.id;

  function scorecard(rows, task) {
    const g = rows.filter((r) => r.task === task);
    const scored = g.filter((r) => r.sev !== "pending");
    const cnt = (s) => scored.filter((r) => r.sev === s).length;
    const last = g[g.length - 1];
    return { level: last ? last.to : "A0", cases: g.length, scored: scored.length,
             pending: g.length - scored.length, severe: cnt("severe"), minor: cnt("minor"),
             lam: last ? last.lam : 0, s: last ? last.s : 0,
             status: last ? last.status : "observing", cool: last ? last.cool || 0 : 0, retakes: last ? last.retakes || 0 : 0 };
  }

  // ---------- SVG 圖表 ----------
  function niceStep(span) {
    const raw = span / 10, p = Math.pow(10, Math.floor(Math.log10(raw)));
    return [1, 2, 5, 10].map((m) => m * p).find((s) => s >= raw) || raw;
  }

  function chart(o) {
    const W = o.width || 560, H = o.height || 220;
    const M = Object.assign({ l: 44, r: 16, t: 18, b: 28 }, o.margin || {});
    const x0 = o.xMin ?? MIN, x1 = o.xMax ?? MAX;
    const X = (s) => M.l + ((s - x0) / Math.max(1, x1 - x0)) * (W - M.l - M.r);
    const Y = (v) => M.t + (1 - (v - o.yMin) / (o.yMax - o.yMin)) * (H - M.t - M.b);
    const p = [`<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.label || "")}">`];
    const xs = niceStep(x1 - x0);
    for (let s = Math.ceil(x0 / xs) * xs; s <= x1; s += xs)
      p.push(`<text x="${X(s)}" y="${H - M.b + 18}" text-anchor="middle">${s}</text>`);
    for (const t of o.yTicks) {
      p.push(`<line class="grid" x1="${M.l}" x2="${W - M.r}" y1="${Y(t.v)}" y2="${Y(t.v)}"/>`,
        `<text x="${M.l - 8}" y="${Y(t.v) + 4}" text-anchor="end">${esc(t.label ?? t.v)}</text>`);
    }
    p.push(`<line class="axis" x1="${M.l}" x2="${W - M.r}" y1="${H - M.b}" y2="${H - M.b}"/>`);
    for (const r of o.rules || []) {
      p.push(`<line x1="${M.l}" x2="${W - M.r}" y1="${Y(r.y)}" y2="${Y(r.y)}" stroke="${r.color}" stroke-width="1.2" stroke-dasharray="5 4"/>`,
        `<text class="rule-label" x="${W - M.r}" y="${Y(r.y) - 6}" text-anchor="end" style="fill:${r.color}">${esc(r.label)}</text>`);
    }
    if (o.cursor) p.push(`<line class="cursor" x1="${X(state.n)}" x2="${X(state.n)}" y1="${M.t}" y2="${H - M.b}"/>`);
    for (const ln of o.lines || []) {
      if (!ln.pts.length) continue;
      let d = "";
      ln.pts.forEach(([s, v], i) => {
        const x = X(s), y = Y(v) + (ln.offset || 0);
        d += i === 0 ? `M${x},${y}` : ln.step ? `H${x}V${y}` : `L${x},${y}`;
      });
      if (ln.step && ln.extendTo) d += `H${X(ln.extendTo)}`;
      p.push(`<path d="${d}" fill="none" stroke="${ln.color}" stroke-width="${ln.width || 1.6}" stroke-linejoin="round"/>`);
    }
    for (const m of o.markers || []) {
      const x = X(m.seq), y = Y(m.y) + (m.offset || 0), r = m.r || 5;
      const cls = m.pulse ? ' class="pulse"' : "";
      const d = m.shape === "up" ? `M${x},${y - r} L${x + r},${y + r * .75} L${x - r},${y + r * .75}Z`
        : m.shape === "down" ? `M${x},${y + r} L${x + r},${y - r * .75} L${x - r},${y - r * .75}Z`
        : `M${x - r * .75},${y} a${r * .75},${r * .75} 0 1,0 ${r * 1.5},0 a${r * .75},${r * .75} 0 1,0 -${r * 1.5},0`;
      p.push(`<path${cls} d="${d}" fill="${m.color}" stroke="#fff" stroke-width="1.5"><title>${esc(m.title || "")}</title></path>`);
    }
    if (o.note) p.push(`<text x="${(M.l + W - M.r) / 2}" y="${(M.t + H - M.b) / 2 + 4}" text-anchor="middle">${esc(o.note)}</text>`);
    p.push("</svg>");
    return p.join("");
  }

  function segments(rows, keep, key) {
    const segs = [];
    let cur = null, prev = null;
    for (const r of rows) {
      if (!keep(r)) { cur = null; prev = r.from; continue; }
      if (!cur || r.from !== prev) { cur = []; segs.push(cur); }
      cur.push([r.seq, r[key]]);
      prev = r.from;
    }
    return segs;
  }

  function lambdaChart(task, rows) {
    const all = CASES.filter((r) => r.task === task && r.from !== "A2");
    const g = rows.filter((r) => r.task === task);
    const ups = [...new Set([G.A0.upper, G.A1.upper])], lows = [...new Set([G.A0.lower, G.A1.lower])];
    const yMax = Math.max(...ups, ...all.map((r) => r.lam)) + 0.8;
    const yMin = Math.min(...lows, ...all.map((r) => r.lam)) - 0.8;
    const ticks = [];
    for (let v = Math.ceil(yMin); v <= Math.floor(yMax); v += 2) ticks.push({ v, label: fmt(v, 0) });
    return chart({
      label: `${TL(task)} SPRT Λ`, width: 680, height: 240, yMin, yMax, yTicks: ticks, cursor: true,
      rules: [...ups.map((u) => ({ y: u, color: COLOR.success, label: `升等門檻 ${u.toFixed(3)}` })),
              ...lows.map((l) => ({ y: l, color: COLOR.stopped, label: `不合格門檻 ${fmt(l, 3)}` }))],
      lines: segments(g, (r) => r.from !== "A2", "lam").map((pts) => ({ pts, color: taskColor(task) })),
      markers: g.filter((r) => r.event && r.from !== "A2").map((r) => {
        const e = evById(r.event);
        return { seq: r.seq, y: r.lam, color: e.type === "promotion" ? COLOR.success : COLOR.stopped,
                 shape: e.type === "promotion" ? "up" : "dot", title: `${e.id} ${e.note}` };
      }),
      note: g.length ? "" : "尚無案件",
    });
  }

  function cusumChart(task, rows) {
    const all = CASES.filter((r) => r.task === task && r.from === "A2");
    const g = rows.filter((r) => r.task === task);
    const a2 = g.filter((r) => r.from === "A2");
    const yMax = Math.max(CU.h + 1, ...all.map((r) => r.s + 0.4));
    const ticks = [];
    for (let v = 0; v <= yMax; v += 1) ticks.push({ v });
    return chart({
      label: `${TL(task)} CUSUM S`, width: 460, height: 240, yMin: 0, yMax, yTicks: ticks, cursor: true,
      rules: [{ y: CU.h, color: COLOR.error, label: `降級門檻 h = ${CU.h}` }],
      lines: segments(g, (r) => r.from === "A2", "s").map((pts) => ({ pts, color: COLOR.cusum })),
      markers: a2.filter((r) => r.event).map((r) => ({ seq: r.seq, y: r.s, color: COLOR.error, shape: "down",
        pulse: state.pulse === r.event, title: r.event })),
      note: a2.length ? "" : "尚未進入 A2，CUSUM 尚未開始累積",
    });
  }

  function levelChart(rows) {
    const lv = { A0: 0, A1: 1, A2: 2 };
    const lines = [], markers = [];
    TASKS.forEach((t, i) => {
      const g = rows.filter((r) => r.task === t);
      if (!g.length) return;
      const off = i === 0 ? -3 : 3;
      lines.push({ pts: [[MIN, lv[g[0].from]]].concat(g.map((r) => [r.seq, lv[r.to]])), step: true,
                   extendTo: state.n, color: taskColor(t), width: 2, offset: off });
      g.filter((r) => r.event).forEach((r) => {
        const e = evById(r.event);
        if (STAY.has(e.type)) return;
        markers.push({ seq: r.seq, y: lv[r.to], offset: off, shape: e.type === "promotion" ? "up" : "down",
                       color: e.type === "promotion" ? COLOR.success : COLOR.error, title: `${e.id} ${e.note}` });
      });
    });
    return chart({ label: "等級時間軸", width: 1180, height: 200, margin: { l: 96 }, yMin: -0.4, yMax: 2.4, cursor: true,
      yTicks: [{ v: 0, label: "A0 見習" }, { v: 1, label: "A1 逐筆覆核" }, { v: 2, label: "A2 抽查" }], lines, markers });
  }

  // ---------- 共用片段 ----------
  const header = (title, desc, actions = "") =>
    `<div class="page-header"><div><h1>${title}</h1>${desc ? `<p>${desc}</p>` : ""}</div><div class="actions">${actions}</div></div>`;
  const container = (title, body, { count, desc, actions = "", flush = false } = {}) =>
    `<div class="container"><div class="container-header"><div><h2>${title}${count != null ? `<span class="cnt">(${count})</span>` : ""}</h2>${desc ? `<div class="desc">${desc}</div>` : ""}</div>${actions}</div>
     <div class="container-body ${flush ? "flush" : ""}">${body}</div></div>`;
  const levelStatus = (L) => status(LEVEL[L].status, `${L} ${LEVEL[L].name}`);
  const sevStatus = (s) => status(SEV[s][1], SEV[s][0]);

  // ---------- 通知列 ----------
  function renderFlashbar() {
    const evs = eventsUpto(state.n);
    const items = [];
    for (const [t, e] of Object.entries(frozenBy(evs))) {
      if (state.dismissed.has(e.id)) continue;
      items.push(`<div class="flash error ${state.fresh === e.id ? "enter" : ""}">${ICON.error}
        <div class="f-body"><div class="f-title">${TL(t)}已降級：${e.from} → ${e.to}，立即生效</div>
        <div class="f-text">第 ${e.seq} 件（${esc(e.caseId)}）CUSUM 超過門檻。自動送出已凍結，回到逐筆覆核。</div></div>
        <div class="f-act"><button class="f-btn" data-goto-event="${e.id}">檢視稽核紀錄</button><button class="f-x" data-dismiss="${e.id}" aria-label="關閉">×</button></div></div>`);
    }
    for (const e of pendingPromos(evs)) {
      if (state.dismissed.has(e.id)) continue;
      items.push(`<div class="flash warning">${ICON.warning}
        <div class="f-body"><div class="f-title">待主管核准：${TL(e.task)} ${e.from} → ${e.to}</div>
        <div class="f-text">${e.id}，第 ${e.seq} 件 SPRT 過升等門檻。核准後生效，且 L 等級需重新評估。</div></div>
        <div class="f-act"><button class="f-btn" data-approve="${e.id}">核准</button><button class="f-x" data-dismiss="${e.id}" aria-label="關閉">×</button></div></div>`);
    }
    $("#flashbar").innerHTML = items.join("");
    state.fresh = null;
  }

  // ---------- 頁面：總覽 ----------
  function renderOverview() {
    const rows = rowsUpto(state.n), evs = eventsUpto(state.n);
    const pend = pendingPromos(evs), frozen = frozenBy(evs);
    const promos = evs.filter((e) => e.type === "promotion").length;
    const demos = evs.filter((e) => e.type === "demotion").length;

    const summary = `<div class="cols" style="grid-template-columns:repeat(4,1fr)">
      <div><div class="kv-k">已處理案件</div><div class="kv-v big">${state.n}<span style="font-size:14px;color:var(--ink-3)"> / ${MAX}</span></div></div>
      <div><div class="kv-k">升等事件</div><div class="kv-v big">${promos}</div></div>
      <div><div class="kv-k">降級事件</div><div class="kv-v big" style="${demos ? "color:var(--error)" : ""}">${demos}</div></div>
      <div><div class="kv-k">待主管核准</div><div class="kv-v big" style="${pend.length ? "color:var(--warning)" : ""}">${pend.length}</div></div></div>`;

    const trs = TASKS.map((t) => {
      const c = scorecard(rows, t);
      const pe = pend.find((e) => e.task === t);
      const fz = frozen[t];
      // 只改顯示：升等待主管核准時，等級與授權方式先以升等前的等級呈現，自動送出顯示「核准後啟用」（引擎等級不變）
    const shown = pe ? pe.from : c.level;
    const auto = fz ? status("error", "已凍結")
      : pe && pe.to === "A2" ? status("warning", "核准後啟用")
      : shown === "A2" ? status("success", "啟用") : status("stopped", "未授權");
      const stat = c.level === "A2" ? `S = ${fmt(c.s)}`
        : c.status === "locked" ? status("error", "已鎖定")
        : c.status === "capped" ? status("stopped", "已達風險上限")
        : c.status === "cooldown" || (c.status === "rejected" && c.cool) ? `冷卻中・剩 ${c.cool} 件`
        : `Λ = ${fmt(c.lam)}`;
      const retake = c.level !== "A2" && c.retakes && RT.max_retakes != null
        ? `<div class="muted" style="font-size:12px">已判不合格 ${c.retakes} 次・可重考 ${RT.max_retakes} 次</div>` : "";
      const thr = c.level === "A2" ? `h = ${CU.h}` : `${fmt(G[c.level].lower, 2)} ～ ${G[c.level].upper.toFixed(2)}`;
      const todo = pe ? `<button class="btn sm primary" data-approve="${pe.id}">核准 ${pe.id}</button>`
        : fz ? `<a href="#events" data-goto-event="${fz.id}">檢視 ${fz.id}</a>`
        : c.status === "locked" ? status("error", "需主管覆核") : '<span class="muted">—</span>';
      return `<tr class="${state.flashTask === t ? "row-alert" : ""}">
        <td><span style="display:inline-block;width:8px;height:8px;background:${taskColor(t)};margin-right:8px"></span>${TL(t)}${D.risk ? ` <a class="risk-tag" href="#params" title="風險等級（示範假設）">${esc(D.risk.taskRisk[t] || "")}</a>` : ""}</td>
        <td>${levelStatus(shown)}${pe ? `<div class="muted" style="font-size:12px">升等 ${pe.to} 待核准</div>` : ""}</td>
        <td class="muted">${LEVEL[shown].mode}</td>
        <td class="num">${c.scored}</td>
        <td class="num">${c.scored ? pct(c.severe / c.scored) : "—"}<span class="muted"> (${c.severe})</span></td>
        <td class="num">${stat}${retake}</td><td class="num muted">${thr}</td>
        <td>${auto}</td><td>${todo}</td></tr>`;
    }).join("");
    state.flashTask = null;

    const table = `<table class="tbl"><thead><tr><th>任務</th><th>目前等級</th><th>授權方式</th><th class="num">已評估</th>
      <th class="num">嚴重錯誤率</th><th class="num">統計量</th><th class="num">門檻</th><th>自動送出</th><th>待辦</th></tr></thead><tbody>${trs}</tbody></table>`;

    const legendTasks = TASKS.map((t) => `<span><i style="background:${taskColor(t)}"></i>${TL(t)}</span>`).join("");
    const charts = TASKS.map((t) => container(`${TL(t)}：統計量`, `<div class="two">
        <div><div class="sub-h">升等 · SPRT Λ</div><div class="sub-d">在 A0、A1 累積；過綠線升等；過灰線判不合格，冷卻 ${RT.cooldown} 件後重考</div>${lambdaChart(t, rows)}
          <div class="legend"><span><i style="background:${taskColor(t)}"></i>Λ</span><span><i class="dash" style="border-color:${COLOR.success}"></i>升等門檻</span><span><i class="dash" style="border-color:${COLOR.stopped}"></i>不合格門檻</span></div></div>
        <div><div class="sub-h">降級 · CUSUM S</div><div class="sub-d">只在 A2 累積；超過紅線立即降級</div>${cusumChart(t, rows)}
          <div class="legend"><span><i style="background:${COLOR.cusum}"></i>S</span><span><i class="dash" style="border-color:${COLOR.error}"></i>降級門檻 h</span></div></div>
      </div>`)).join("");

    $("#page-overview").innerHTML =
      header("總覽", `各任務線的授權等級與統計量，顯示到第 ${state.n} 件。只有嚴重錯誤計入統計；升等需主管核准，降級立即生效。`,
        '<button class="btn" data-next-event>下一個事件</button>') +
      container("本期摘要", summary) +
      container("任務線狀態", table, { count: TASKS.length, flush: true }) +
      roiSection(rows, evs) +
      container("等級時間軸", levelChart(rows) + `<div class="legend">${legendTasks}<span>▲ 升等</span><span>▼ 降級</span><span>虛線：目前播放位置</span></div>`) +
      charts;
  }

  // ---------- 效益試算（ROI，假設值） ----------
  const ROI_FIELDS = [
    ["monthlyCases", "每月案件數", "件", 1, 0],
    ["writeMin", "人工撰寫一封", "分鐘", 0.5, 0],
    ["reviewMin", "覆核一封草稿", "分鐘", 0.5, 0],
    ["sampleRate", "A2 抽查率", "%", 1, 100],
  ];
  // 升等要主管核准才生效：待核准的任務線仍以升等前的等級計算
  function effectiveLevels(rows, evs) {
    const pend = pendingPromos(evs);
    const out = {};
    for (const t of TASKS) {
      const pe = pend.find((e) => e.task === t);
      out[t] = pe ? pe.from : scorecard(rows, t).level;
    }
    return out;
  }
  const taskCounts = () => Object.fromEntries(TASKS.map((t) => [t, CASES.filter((r) => r.task === t).length]));

  function roiResult(rows, evs) {
    const r = window.ROI.compute(effectiveLevels(rows, evs), taskCounts(), state.roi);
    const h = (x) => x.toLocaleString(undefined, { maximumFractionDigits: 0 });
    const pend = pendingPromos(evs);
    const trs = r.rows.map((x) => `<tr><td>${TL(x.task)}</td><td class="num">${pct(x.share, 0)}</td>
      <td>${levelStatus(x.level)}${pend.some((e) => e.task === x.task) ? '<div class="muted" style="font-size:12px">升等待核准，暫以原等級計</div>' : ""}</td>
      <td class="num">${x.minutes.toFixed(1)}</td><td class="num">${h(x.cases)}</td><td class="num hl">${h(x.savedHours)}</td><td class="num">${h(x.allA2SavedHours)}</td></tr>`).join("");
    return `<div class="cols" style="grid-template-columns:repeat(3,1fr);margin-bottom:16px">
        <div><div class="kv-k">每月省下工時（目前等級）</div><div class="kv-v big">${h(r.savedHours)}<span style="font-size:14px;color:var(--ink-3)"> 小時</span></div><div class="hint">全人工 ${h(r.baselineHours)} 小時的 ${pct(r.savedPct)}</div></div>
        <div><div class="kv-k">約當全職人力</div><div class="kv-v big">${r.fte.toFixed(1)}<span style="font-size:14px;color:var(--ink-3)"> 人</span></div><div class="hint">每人每月 ${r.params.hoursPerFte} 小時</div></div>
        <div><div class="kv-k">若全部任務升到 A2</div><div class="kv-v big">${h(r.allA2SavedHours)}<span style="font-size:14px;color:var(--ink-3)"> 小時</span></div><div class="hint">約 ${r.allA2Fte.toFixed(1)} 人；上限參考</div></div></div>
      <table class="tbl"><thead><tr><th>任務</th><th class="num">占比</th><th>計算用等級</th><th class="num">每封人工分鐘</th><th class="num">每月件數</th><th class="num">每月省下工時</th><th class="num">全部 A2 時</th></tr></thead><tbody>${trs}</tbody></table>`;
  }

  function roiSection(rows, evs) {
    if (!window.ROI || !state.roi) return "";
    const inputs = ROI_FIELDS.map(([k, label, unit, step, scale]) => {
      const v = scale ? +(state.roi[k] * scale).toFixed(2) : state.roi[k];
      return `<label class="roi-in"><span class="kv-k">${label}</span><span><input class="input" type="number" min="0" ${scale ? `max="${scale}"` : ""} step="${step}" value="${v}" data-roi="${k}" data-scale="${scale}"> ${unit}</span></label>`;
    }).join("");
    return container("效益試算", `
      <div class="roi-inputs">${inputs}<button class="btn sm" data-roi-reset>恢復預設</button></div>
      <div id="roi-result">${roiResult(rows, evs)}</div>
      <div class="hint">⚠ 所有參數都是<b>假設值（示意）</b>，可自行修改；不是示範銀行或任何真實銀行的數據。任務占比取自合成資料。
      每封人工分鐘：A0 = 人工撰寫，A1 = 覆核草稿，A2 = 抽查率 × 覆核。升等需主管核准後才計入。</div>`,
      { desc: `依第 ${state.n} 件時各任務線的授權等級，估算每月省下的人工工時` });
  }

  // ---------- 頁面：案件覆核 ----------
  function filteredCases() {
    const f = state.filters, q = f.q.trim().toLowerCase();
    return rowsUpto(state.n).filter((r) =>
      (f.task === "all" || r.task === f.task) && (f.sev === "all" || r.sev === f.sev) && (!f.changed || r.changed) &&
      (!q || r.id.toLowerCase().includes(q) || r.customer.toLowerCase().includes(q) || r.cat.toLowerCase().includes(q))
    ).reverse();
  }

  function renderCases() {
    const f = state.filters;
    const rows = filteredCases();
    const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
    state.casePage = clamp(state.casePage, 0, pages - 1);
    const pageRows = rows.slice(state.casePage * PAGE_SIZE, (state.casePage + 1) * PAGE_SIZE);
    let sel = rows.find((r) => r.id === state.selCase) || rows.find((r) => r.sev === "severe") || rows[0];
    if (sel) state.selCase = sel.id;

    const opt = (v, l, cur) => `<option value="${v}" ${v === cur ? "selected" : ""}>${l}</option>`;
    const tools = `<div class="toolbar">
      <input class="input" data-filter="q" placeholder="搜尋案件編號、內容或類別" value="${esc(f.q)}" style="width:240px">
      <select class="input" data-filter="task">${opt("all", "全部任務", f.task)}${TASKS.map((t) => opt(t, TL(t), f.task)).join("")}</select>
      <select class="input" data-filter="sev">${opt("all", "全部判定", f.sev)}${Object.keys(SEV).map((k) => opt(k, SEV[k][0], f.sev)).join("")}</select>
      <label class="check"><input type="checkbox" data-filter="changed" ${f.changed ? "checked" : ""}>只看行員有修改</label></div>`;
    const trs = pageRows.map((r) => `<tr class="click ${sel && r.id === sel.id ? "sel" : ""}" data-case="${r.id}">
      <td class="num muted">${r.seq}</td><td><a href="javascript:void 0">${esc(r.id)}</a></td><td>${TL(r.task)}</td>
      <td>${r.from}</td><td>${sevStatus(r.sev)}</td><td class="muted">${esc(r.cat || "—")}</td>
      <td>${r.changed ? "是" : '<span class="muted">否</span>'}</td><td>${r.event ? `<a href="#events" data-goto-event="${r.event}">${r.event}</a>` : ""}</td></tr>`).join("");
    const from = rows.length ? state.casePage * PAGE_SIZE + 1 : 0, to = Math.min(rows.length, (state.casePage + 1) * PAGE_SIZE);
    const table = `<div style="padding:14px 16px;border-bottom:1px solid var(--divider)">${tools}</div>
      <table class="tbl"><thead><tr><th class="num">序號</th><th>案件編號</th><th>任務</th><th>處理時等級</th><th>AI 判定</th><th>錯誤類別</th><th>行員修改</th><th>事件</th></tr></thead>
      <tbody>${trs || '<tr><td colspan="8" class="muted" style="text-align:center;padding:30px">沒有符合條件的案件</td></tr>'}</tbody></table>
      <div class="table-foot"><span>${from}–${to}，共 ${rows.length} 件</span>
        <span class="pager"><button data-page-step="-1" ${state.casePage === 0 ? "disabled" : ""}>‹ 上一頁</button>
        <span class="pg">${state.casePage + 1} / ${pages}</span>
        <button data-page-step="1" ${state.casePage >= pages - 1 ? "disabled" : ""}>下一頁 ›</button></span></div>`;

    let detail = "";
    if (sel) {
      const seg = (arr, cls) => arr.map(([op, t]) => op === "eq" ? esc(t) : `<span class="${cls}">${esc(t)}</span>`).join("").replace(/\n/g, "<br>");
      const ev = sel.event ? evById(sel.event) : null;
      const notes = [];
      if (sel.seeded && sel.seeded !== sel.sev) notes.push(`埋點預設答案為「${SEV[sel.seeded]?.[0] || sel.seeded}」，與 AI 判定不同。`);
      if (!SEV[sel.rawSev]) notes.push(`原始 severity=${esc(JSON.stringify(sel.rawSev))} 無法辨識，引擎當作評估失敗，不計入統計。`);
      const evType = ev ? (ev.type === "demotion" ? "error" : ev.type === "promotion" ? "info" : "warning") : "";
      detail = container(`案件詳細：${esc(sel.id)}`, `
        <div class="kv-row">
          <div><div class="kv-k">任務</div><div class="kv-v">${TL(sel.task)}</div></div>
          <div><div class="kv-k">序號</div><div class="kv-v num">${sel.seq}</div></div>
          <div><div class="kv-k">處理時等級</div><div class="kv-v">${levelStatus(sel.from)}</div></div>
          <div><div class="kv-k">AI 判定</div><div class="kv-v">${sevStatus(sel.sev)}</div></div>
          <div><div class="kv-k">錯誤類別</div><div class="kv-v">${esc(sel.cat || "—")}</div></div>
        </div>
        ${ev ? `<div class="alert-inline ${evType}">${ICON[evType]}<div>此案件觸發 <b>${ev.id}（${EV[ev.type]}）</b>：${esc(ev.note)}</div></div>` : ""}
        <div class="field-label">客戶訊息</div>
        <div class="quote">${esc(sel.customer)}</div>
        <div class="diff-cols">
          <div><div class="field-label">agent 草稿　<span class="d-del">刪除</span> 為行員刪掉的字</div><div class="diff-box">${seg(sel.draftDiff, "d-del")}</div></div>
          <div><div class="field-label">行員最終版　<span class="d-ins">新增</span> 為行員補上的字</div><div class="diff-box">${seg(sel.finalDiff, "d-ins")}</div></div>
        </div>
        <div class="reason"><div class="field-label">AI 評估員理由</div><div>${esc(sel.reason || "—")}</div>
        ${notes.map((n) => `<div class="hint">${n}</div>`).join("")}</div>`, { desc: "agent 草稿與行員最終版逐字比對" });
    }

    const focusQ = document.activeElement?.dataset?.filter === "q";
    $("#page-cases").innerHTML =
      header("案件覆核", "agent 每件草稿都由行員處理，AI 評估員比對兩個版本並判定嚴重度。只顯示到目前播放位置。") +
      container("案件", table, { count: rows.length, flush: true }) + detail;
    if (focusQ) { const i = $('[data-filter="q"]'); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }
  }

  // ---------- 頁面：事件與稽核 ----------
  function eventStatus(e, evs) {
    if (e.type === "demotion") return status("error", "已生效（立即）");
    if (e.type === "sprt_rejected") return status("stopped", "維持原等級・冷卻後重考");
    if (e.type === "sprt_locked") return status("error", "鎖定・需主管覆核");
    if (e.type === "reset") return status("info", "已重置回 A0");
    if (state.approved.has(e.id)) return status("success", "已核准");
    if (isCurrentPromo(e, evs)) return status("warning", "待主管核准");
    // 後面已有事件：第一個後續事件是判不合格／鎖定（不改等級）→ 已在新等級考核，視為已生效；否則被後續異動取代
    const next = evs.filter((x) => x.task === e.task && x.seq > e.seq).sort((a, b) => a.seq - b.seq)[0];
    return next && STAY.has(next.type) ? status("warning", `未核准・引擎已在 ${e.to} 考核`)
      : status("stopped", "已被後續事件取代");
  }

  // ---------- 稽核紀錄完整性（hash chain） ----------
  const TAMPER_MARK = "【此筆紀錄已被竄改】";
  function chainEvents(evs) {
    if (!state.tampered) return evs;
    return evs.map((e) => (e.id === state.tampered ? { ...e, note: e.note + TAMPER_MARK } : e));
  }
  function integritySection(evs, selId) {
    if (!window.AuditChain || !evs.length || !evs[0].hash) return "";
    const v = window.AuditChain.verify(chainEvents(evs));
    const short = (h) => (h ? `<code>${h.slice(0, 12)}…</code>` : "—");
    const trs = evs.map((e, i) => {
      const r = v.rows[i];
      return `<tr class="${r.ok ? "" : "row-bad"}"><td>${e.id}${state.tampered === e.id ? ' <span class="muted">（已竄改）</span>' : ""}</td><td>${EV[e.type]}</td>
        <td class="num">${short(e.prevHash)}</td><td class="num">${short(e.hash)}</td><td class="num">${short(r.computed)}</td>
        <td>${r.ok ? status("success", "相符") : status("error", e.id === v.brokenAt ? "不符" : "不可信（前面斷鏈）")}</td></tr>`;
    }).join("");
    const banner = v.ok
      ? `<div class="alert-inline info" style="margin:0 0 14px">${ICON.success}<div><b>紀錄完整、未偵測到竄改</b>：${v.count} 筆事件的 hash chain 全部驗證通過。最後一筆 hash <code>${v.head.slice(0, 16)}…</code></div></div>`
      : `<div class="alert-inline error" style="margin:0 0 14px">${ICON.error}<div><b>驗證失敗：${v.brokenAt} 的紀錄被改過</b>（${v.reason}）。${v.brokenAt} 之後的紀錄也無法再信任。</div></div>`;
    const target = selId || evs[evs.length - 1].id;
    const actions = state.tampered
      ? `<button class="btn sm primary" data-tamper="">還原</button>`
      : `<button class="btn sm" data-tamper="${target}">模擬竄改 ${target}</button>`;
    return container("稽核紀錄完整性（hash chain）", `${banner}
      <table class="tbl"><thead><tr><th>事件</th><th>類型</th><th class="num">前一筆 hash</th><th class="num">紀錄的 hash</th><th class="num">瀏覽器重算</th><th>驗證</th></tr></thead><tbody>${trs}</tbody></table>
      <div class="hint">每筆事件的 hash = SHA-256（前一筆 hash ＋ 事件 id、序號、案件、類型、等級變化、說明），由引擎產生；這頁在瀏覽器重算比對。
      「模擬竄改」只改這個瀏覽器記憶體裡的說明文字，不會改到任何檔案。</div>`,
      { count: evs.length, actions, desc: "每筆事件都鏈結前一筆的 hash，改任何一筆都驗證得出來" });
  }

  // ---------- 鎖定 → 重置示範線 ----------
  function resetDemoSection() {
    const R = D.resetDemo;
    if (!R || !R.rows.length) return "";
    const lv = { A0: 0, A1: 1, A2: 2 };
    const x0 = R.rows[0].seq, x1 = R.rows[R.rows.length - 1].seq;
    const evMap = Object.fromEntries(R.events.map((e) => [e.id, e]));
    const MK = { promotion: ["up", COLOR.success], demotion: ["down", COLOR.error], reset: ["down", "#6b3fa0"],
                 sprt_rejected: ["dot", COLOR.stopped], sprt_locked: ["dot", COLOR.error] };
    const markers = R.rows.filter((r) => r.event).map((r) => {
      const e = evMap[r.event], [shape, color] = MK[e.type] || ["dot", COLOR.stopped];
      return { seq: r.seq, y: lv[r.to], shape, color, r: e.type === "sprt_locked" || e.type === "reset" ? 7 : 5, title: `${e.id} ${e.note}` };
    });
    const lockRows = R.rows.filter((r) => r.status === "locked").map((r) => [r.seq, lv[r.to]]);
    const lines = [{ pts: [[x0, lv[R.rows[0].from]]].concat(R.rows.map((r) => [r.seq, lv[r.to]])), step: true, color: taskColor("dispute"), width: 2 }];
    if (lockRows.length) lines.push({ pts: lockRows, color: COLOR.error, width: 5 });
    const svg = chart({ label: "示範線等級時間軸", width: 1180, height: 190, margin: { l: 96 }, yMin: -0.4, yMax: 1.6,
      xMin: x0, xMax: x1, yTicks: [{ v: 0, label: "A0 見習" }, { v: 1, label: "A1 逐筆覆核" }], lines, markers });
    const v = window.AuditChain ? window.AuditChain.verify(R.events) : null;
    const trs = R.events.map((e) => `<tr><td>${e.id}</td><td class="num">${e.seq}</td><td>${EV[e.type] || e.type}</td>
      <td class="num">${STAY.has(e.type) ? `${e.from}（維持）` : `${e.from} → ${e.to}`}</td><td>${esc(e.note)}</td></tr>`).join("");
    return container("鎖定 → 主管覆核 → 重置示範", `${svg}
      <div class="legend"><span>▲ 升等</span><span>● 判不合格（灰）／鎖定（紅）</span><span><i style="background:${COLOR.error}"></i>鎖定期間</span><span style="color:#6b3fa0">▼ 重大變更・重置回 A0</span>
      ${v ? `<span>${v.ok ? status("success", `hash chain 完整（${v.count} 筆）`) : status("error", `hash chain 在 ${v.brokenAt} 失敗`)}</span>` : ""}</div>
      <table class="tbl" style="margin-top:10px"><thead><tr><th>事件</th><th class="num">序號</th><th>類型</th><th class="num">等級變化</th><th>引擎說明</th></tr></thead><tbody>${trs}</tbody></table>
      <div class="hint">獨立的合成序列（${R.meta.cases} 件，只有嚴重程度、沒有信件內容），不影響主線 E01–E05。事件編號 D 開頭。
      重考用完會鎖定在原等級；只有主管覆核並發生重大變更（換模型、改 prompt）後才能重置回 A0，從頭累積證據。</div>`,
      { count: R.events.length, desc: "示範線：爭議處理 3 次判不合格被鎖定，模型更新後重置回 A0 並重新升等" });
  }

  function renderEvents() {
    const evs = eventsUpto(state.n);
    const list = evs.slice().reverse();
    let sel = list.find((e) => e.id === state.selEvent) || list[0];
    if (sel) state.selEvent = sel.id;
    const trs = list.map((e) => {
      const can = e.type === "promotion" && !state.approved.has(e.id) && isCurrentPromo(e, evs);
      return `<tr class="click ${sel && e.id === sel.id ? "sel" : ""}" data-event="${e.id}">
        <td><a href="javascript:void 0">${e.id}</a></td><td class="num">${e.seq}</td><td>${esc(e.caseId)}</td><td>${TL(e.task)}</td>
        <td>${EV[e.type]}</td><td class="num">${STAY.has(e.type) ? `${e.from}（維持）` : `${e.from} → ${e.to}`}</td>
        <td>${eventStatus(e, evs)}</td><td>${can ? `<button class="btn sm primary" data-approve="${e.id}">核准</button>` : ""}</td></tr>`;
    }).join("");
    const nRep = Object.keys(D.reports).length;
    const table = `<table class="tbl"><thead><tr><th>事件</th><th class="num">序號</th><th>案件</th><th>任務</th><th>類型</th><th class="num">等級變化</th><th>狀態</th><th></th></tr></thead>
      <tbody>${trs || `<tr><td colspan="8" class="muted" style="text-align:center;padding:30px">到第 ${state.n} 件為止還沒有事件</td></tr>`}</tbody></table>`;

    let detail = "";
    if (sel) {
      const rep = D.reports[sel.id];
      const can = sel.type === "promotion" && !state.approved.has(sel.id) && isCurrentPromo(sel, evs);
      const rule = sel.type === "promotion" ? ["info", "升等需主管核准後生效；核准後須重新評估 L 等級。"]
        : sel.type === "demotion" ? ["error", "降級立即生效：自動送出已凍結，回到逐筆覆核。"]
        : sel.type === "sprt_locked" ? ["error", `重考 ${RT.max_retakes} 次已用完：鎖定在 ${sel.from}，SPRT 停止累積。需主管覆核；重大變更（模型、prompt）後才可重置。`]
        : ["warning", `SPRT 判定不合格，維持原等級；冷卻 ${RT.cooldown} 件（不計入 SPRT）後 Λ 從 0 重考，最多重考 ${RT.max_retakes} 次。`];
      detail = container(`稽核報告：${sel.id}`, `
        <div class="kv-row">
          <div><div class="kv-k">任務</div><div class="kv-v">${TL(sel.task)}</div></div>
          <div><div class="kv-k">類型</div><div class="kv-v">${EV[sel.type]}</div></div>
          <div><div class="kv-k">等級變化</div><div class="kv-v">${STAY.has(sel.type) ? sel.from : `${sel.from} → ${sel.to}`}</div></div>
          <div><div class="kv-k">觸發案件</div><div class="kv-v">${esc(sel.caseId)}（第 ${sel.seq} 件）</div></div>
          <div><div class="kv-k">狀態</div><div class="kv-v">${eventStatus(sel, evs)}</div></div>
        </div>
        <div class="alert-inline ${rule[0]}">${ICON[rule[0]]}<div>${rule[1]}<br>引擎判定：${esc(sel.note)}</div></div>
        <div class="field-label">稽核報告</div>
        ${rep ? `<div class="report">${esc(rep)}</div>` : `<div class="report placeholder">稽核報告尚未產生（之後由 data/reports.json 提供），暫以引擎判定說明代替。</div>`}`,
        { actions: can ? `<button class="btn primary" data-approve="${sel.id}">主管核准</button>` : "" });
    }
    $("#page-events").innerHTML =
      header("事件與稽核", `每次升降級的依據都留紀錄，可回溯到觸發案件。稽核報告：${nRep ? `data/reports.json（${nRep} 份）` : "尚未提供，先顯示佔位文字"}。`,
        '<button class="btn primary" data-report>匯出監理報表</button>') +
      container("稽核日誌", table, { count: list.length, flush: true }) + integritySection(evs, sel && sel.id) + detail + resetDemoSection();
  }

  // ---------- 頁面：方法與驗證 ----------
  const mi = {
    p: (i) => `<msub><mi>p</mi><mn>${i}</mn></msub>`, pv: (s) => `<msub><mi>p</mi><mi>${s}</mi></msub>`,
    frac: (a, b) => `<mfrac><mrow>${a}</mrow><mrow>${b}</mrow></mfrac>`, om: (x) => `<mn>1</mn><mo>−</mo>${x}`,
    cases: (a, b) => `<mrow><mo>{</mo><mtable columnalign="left left">
      <mtr><mtd><mi>ln</mi><mo>&#x2061;</mo>${a}</mtd><mtd><mtext>&#x2003;嚴重錯誤</mtext></mtd></mtr>
      <mtr><mtd><mi>ln</mi><mo>&#x2061;</mo>${b}</mtd><mtd><mtext>&#x2003;其他</mtext></mtd></mtr></mtable></mrow>`,
  };

  function renderMethod() {
    const g = G.A0;
    const sprtF = `<math display="block"><msub><mi>Λ</mi><mi>n</mi></msub><mo>=</mo><msub><mi>Λ</mi><mrow><mi>n</mi><mo>−</mo><mn>1</mn></mrow></msub><mo>+</mo>${mi.cases(mi.frac(mi.p(1), mi.p(0)), mi.frac(mi.om(mi.p(1)), mi.om(mi.p(0))))}</math>
      <math display="block"><msub><mi>Λ</mi><mi>n</mi></msub><mo>≥</mo><mi>ln</mi><mo>&#x2061;</mo>${mi.frac("<mn>1</mn><mo>−</mo><mi>β</mi>", "<mi>α</mi>")}<mo>=</mo><mn>${g.upper.toFixed(3)}</mn><mo>⇒</mo><mtext>升等（待主管核准）</mtext></math>
      <math display="block"><msub><mi>Λ</mi><mi>n</mi></msub><mo>≤</mo><mi>ln</mi><mo>&#x2061;</mo>${mi.frac("<mi>β</mi>", "<mn>1</mn><mo>−</mo><mi>α</mi>")}<mo>=</mo><mn>${fmt(g.lower, 3)}</mn><mo>⇒</mo><mtext>判不合格</mtext></math>`;
    const cusumF = `<math display="block"><msub><mi>S</mi><mi>n</mi></msub><mo>=</mo><mi>max</mi><mo>(</mo><mn>0</mn><mo>,</mo><msub><mi>S</mi><mrow><mi>n</mi><mo>−</mo><mn>1</mn></mrow></msub><mo>+</mo>${mi.cases(mi.frac(mi.pv("B"), mi.pv("N")), mi.frac(mi.om(mi.pv("B")), mi.om(mi.pv("N"))))}<mo>)</mo></math>
      <math display="block"><msub><mi>S</mi><mi>n</mi></msub><mo>&gt;</mo><mi>h</mi><mo>=</mo><mn>${CU.h}</mn><mo>⇒</mo><mtext>立即降回 A1</mtext></math>`;

    let sim = container("Monte Carlo 驗證", '<div class="muted">尚無模擬結果。請執行 python3 -m analysis.simulate，再重跑 python3 web/build_data.py。</div>');
    const S = D.sim;
    if (S) {
      const hz = S.meta.horizon, c = S.cusum, o = S.old_rule, a = o.analytic_alarm_within_50;
      const opt = (d) => (d ? pct(d.value) : "—");
      const sprtRows = Object.entries(S.sprt).map(([k, v]) => `<tr class="${k.startsWith("handoff") ? "muted" : ""}"><td>${esc(k.replace("->", " → "))}${k.startsWith("handoff") ? "（不採用）" : ""}</td>
        <td class="num">${pct(v.gate.p1, 0)} / ${pct(v.gate.p0, 0)}</td><td class="num">${pct(v.good.promote.value)}</td>
        <td class="num">${v.good.asn.value.toFixed(0)}</td><td class="num">${pct(v.bad.promote.value)}</td>
        <td class="num hl">${pct(v.bad["promote_within_" + hz].value)}</td><td class="num">${opt(v.bad[`promote_within_${hz}_unlimited`])}</td>
        <td class="num">${opt(v.bad["locked_within_" + hz])}</td></tr>`).join("");
      const sweep = S.h_sweep.map((r) => `<tr class="${Math.abs(r.h - CU.h) < 1e-9 ? "hl" : ""}"><td class="num">${r.h}</td>
        <td class="num">${Math.round(r.arl0.value)}</td><td class="num">${pct(r.false_alarm_within_50.value)}</td><td class="num">${r.arl1.value.toFixed(1)}</td></tr>`).join("");
      sim = `
        ${container("驗證：SPRT 升等", `<table class="tbl"><thead><tr><th>關卡</th><th class="num">設計 p₁ / p₀</th><th class="num">合格者升等</th><th class="num">合格者平均件數</th><th class="num">不合格者誤升等</th><th class="num">不合格者 ${hz} 件內升等</th><th class="num">（舊：不限重考）</th><th class="num">不合格者被鎖定</th></tr></thead><tbody>${sprtRows}</tbody></table>`,
          { flush: true, desc: `Monte Carlo：合格者真實錯誤率 ${pct(S.meta.p_good, 0)}、不合格 ${pct(S.meta.p_bad, 0)}；每格 ${S.meta.runs.toLocaleString()} 次，seed ${S.meta.seed}。${hz} 件內升等含重考：冷卻 ${RT.cooldown} 件、最多重考 ${RT.max_retakes} 次（定案）；括號欄為舊規則（不限次數、立即重考）。` })}
        ${container("驗證：CUSUM 降級與舊規則比較", `<table class="tbl"><thead><tr><th>指標</th><th class="num">CUSUM h = ${c.params.h}</th><th class="num">舊規則（50 件 2 次）</th></tr></thead><tbody>
          <tr><td>合格者平均幾件誤降級（ARL0，越大越好）</td><td class="num hl">${Math.round(c.good.arl.value)}</td><td class="num">${Math.round(o.good.arl.value)}</td></tr>
          <tr><td>合格者前 50 件內誤降級（越小越好）</td><td class="num hl">${pct(c.good.alarm_within_50.value)}</td><td class="num">${pct(o.good.alarm_within_50.value)}</td></tr>
          <tr><td>不合格者平均幾件被抓到（ARL1，越小越好）</td><td class="num">${c.bad.arl.value.toFixed(1)}</td><td class="num">${o.bad.arl.value.toFixed(1)}</td></tr>
          <tr><td>不合格者前 50 件內被抓到</td><td class="num">${pct(c.bad.alarm_within_50.value)}</td><td class="num">${pct(o.bad.alarm_within_50.value)}</td></tr></tbody></table>
          <div style="padding:14px 16px"><div class="alert-inline info" style="margin:0">${ICON.info}<div>常被引用的舊規則誤報率 ${pct(a["0.01"])} 是以真實錯誤率 1% 計算；在相同的 ${pct(S.meta.p_good, 0)} 前提下為 ${pct(a[String(S.meta.p_good)])}。</div></div></div>`, { flush: true })}
        ${container("SPRT 升等 OC 曲線與 h 掃描", `<div class="two"><img class="fig" src="figures/sprt_oc_curve.png" alt="SPRT 升等 OC 曲線">
          <table class="tbl"><thead><tr><th class="num">h</th><th class="num">ARL0</th><th class="num">50 件內誤報</th><th class="num">ARL1</th></tr></thead><tbody>${sweep}</tbody></table></div>`)}
        ${container("CUSUM 門檻 h 的取捨", `<img class="fig" src="figures/cusum_h_tradeoff.png" alt="CUSUM 門檻 h 的取捨">`)}`;
    }

    $("#page-method").innerHTML =
      header("方法與驗證", "升降級完全由確定性統計規則決定；LLM 只負責錯誤分級與說明文字。只有嚴重錯誤計入統計，評估失敗的案件不計入。") +
      `<div class="two" style="grid-template-columns:1fr 1fr;gap:20px">
        ${container("升等：序貫機率比檢定（SPRT）", `<div class="formula">${sprtF}</div><div class="hint">每件更新一次，不必等固定件數。過上門檻升一級（需主管核准、L 等級重評）；過下門檻判不合格：留在原等級，冷卻 ${RT.cooldown} 件後重考，最多重考 ${RT.max_retakes} 次，用完鎖定並需主管覆核。</div>`)}
        ${container("降級：累積和管制（CUSUM）", `<div class="formula">${cusumF}</div><div class="hint">只在 A2（自動送出、事後抽查）累積。短時間內嚴重錯誤變多就超過 h，立即降回 A1 並凍結自動送出。</div>`)}
      </div>` + sim;
  }

  function riskSection() {
    const R = D.risk;
    if (!R) return "";
    const ST = (D.sim && D.sim.risk_tiers) || {};
    const used = new Set(Object.values(R.taskRisk));
    const rows = Object.entries(R.tiers).map(([k, t]) => {
      const s = ST[k], g = t.gate;
      const clean = s ? s.clean_to_promote : Math.ceil(g.upper / Math.log((1 - g.p1) / (1 - g.p0)));
      return `<tr class="${used.has(k) ? "hl" : ""}"><td><b>${k}</b> ${esc(t.label)}${used.has(k) ? '<div class="muted" style="font-size:12px">主線兩條任務線</div>' : ""}</td>
        <td class="muted">${esc(t.example)}</td><td class="num">${pct(g.p1, 0)} / ${pct(g.p0, 0)}</td><td class="num">${pct(g.alpha, 1)}</td>
        <td class="num">${g.upper.toFixed(2)} / ${fmt(g.lower, 2)}</td><td class="num">${t.maxLevel === "A0" ? "—" : clean}</td><td>${levelStatus(t.maxLevel)}</td>
        <td class="num">${s ? pct(s.good.promote.value) : "—"}</td><td class="num">${s ? pct(s.bad.promote.value) : "—"}</td></tr>`;
    }).join("");
    const evTxt = (st) => st.events.length
      ? st.events.map((e) => `第 ${e.seq} 件${EV[e.type]}${e.type === "promotion" || e.type === "demotion" ? `→${e.to}` : ""}`).join("、")
      : "沒有任何事件";
    const wi = R.whatIf.map((w) => `<tr><td>${TL(w.task)}</td><td>${esc(R.taskRisk[w.task])} → <b>${esc(w.tier)}</b></td>
      <td>${evTxt(w.now)}；最終 ${w.now.final}</td><td>${evTxt(w.alt)}；最終 <b>${w.alt.final}</b></td></tr>`).join("");
    return container("風險分級（示範假設）", `<table class="tbl"><thead><tr><th>等級</th><th>情境例</th><th class="num">p₁ / p₀</th><th class="num">α = β</th><th class="num">升等 / 不合格門檻</th><th class="num">無錯升等件數</th><th>自主等級上限</th><th class="num">合格者升等</th><th class="num">不合格者誤升等</th></tr></thead><tbody>${rows}</tbody></table>
      <div style="padding:14px 16px"><div class="sub-h">what-if：任務線改列 L3（不改主線）</div>
      <table class="tbl" style="margin-top:6px"><thead><tr><th>任務</th><th>風險等級</th><th>現況（主線）</th><th>改列後</th></tr></thead><tbody>${wi}</tbody></table>
      <div class="hint">分級方式參考金管會《金融業運用代理 AI 安全諮詢文件》第四章（L1–L4 為示意，三軸評估、就高不就低，自動化程度變更時重新分級）。
      這裡把等級對應到 SPRT 參數與自主等級上限：風險越高，α 越小、p₀ 越嚴、上限越低。<b>參數為示範假設，不是監理規定。</b>
      主線兩條任務線對應 L2（等於目前的 strict 參數），所以事件 E01–E05 不變；每次升等都提示「L 等級需重新評估」。
      模擬：合格者真實錯誤率 2%、不合格者 10%，單次判定。</div></div>`,
      { flush: true, count: Object.keys(R.tiers).length, desc: "風險越高，升等要的證據越多、誤升等越少，自主等級上限越低" });
  }

  function renderParams() {
    const row = (name, gate) => `<tr><td>${name}</td><td>SPRT</td><td class="num">${pct(gate.p1, 0)}</td><td class="num">${pct(gate.p0, 0)}</td>
      <td class="num">${pct(gate.alpha, 0)} / ${pct(gate.beta, 0)}</td><td class="num">${gate.upper.toFixed(3)} / ${fmt(gate.lower, 3)}</td></tr>`;
    const nRep = Object.keys(D.reports).length;
    $("#page-params").innerHTML =
      header("參數設定", `目前使用 preset「${esc(D.meta.preset)}」。參數集中在 engine/config.py；切換 preset 後重跑 python3 web/build_data.py --preset 名稱。`) +
      container("升等關卡", `<table class="tbl"><thead><tr><th>關卡</th><th>方法</th><th class="num">合格錯誤率 p₁</th><th class="num">不合格錯誤率 p₀</th><th class="num">α / β</th><th class="num">升等 / 不合格門檻</th></tr></thead>
        <tbody>${row("A0 → A1", G.A0)}${row("A1 → A2", G.A1)}</tbody></table>`, { flush: true, count: 2 }) +
      container("降級規則", `<table class="tbl"><thead><tr><th>適用等級</th><th>方法</th><th class="num">正常錯誤率 p<sub>N</sub></th><th class="num">惡化錯誤率 p<sub>B</sub></th><th class="num">門檻 h</th><th>生效</th></tr></thead>
        <tbody><tr><td>A2 抽查</td><td>CUSUM</td><td class="num">${pct(CU.p_normal, 0)}</td><td class="num">${pct(CU.p_bad, 0)}</td><td class="num">${CU.h}</td><td>立即，凍結自動送出</td></tr></tbody></table>`, { flush: true, count: 1 }) +
      riskSection() +
      container("判不合格後", `<table class="tbl"><thead><tr><th>適用等級</th><th class="num">冷卻件數</th><th class="num">最多重考</th><th>重考用完</th></tr></thead>
        <tbody><tr><td>A0、A1</td><td class="num">${RT.cooldown}（不含評估失敗）</td><td class="num">${RT.max_retakes ?? "不限"} 次</td><td>鎖定在原等級、SPRT 停止累積；需主管覆核，重大變更後才可重置</td></tr></tbody></table>`, { flush: true, count: 1 }) +
      container("資料來源", `<div class="cols" style="grid-template-columns:repeat(3,1fr)">
        <div><div class="kv-k">案件</div><div class="kv-v">${esc(D.meta.source)}</div></div>
        <div><div class="kv-k">時間線</div><div class="kv-v">${esc(D.meta.timelineNote)}</div></div>
        <div><div class="kv-k">稽核報告</div><div class="kv-v">${nRep ? `data/reports.json（${nRep} 份）` : "尚未提供"}</div></div></div>`);
  }


  // ---------- 頁面：評估員考核 ----------
  const A = D.audit || null;
  const LBL_KEY = "auditLabels:v1:" + (A ? A.seed : "");
  const SEV3 = ["none", "minor", "severe"];
  const loadLabels = () => { try { return JSON.parse(localStorage.getItem(LBL_KEY)) || {}; } catch (_) { return {}; } };
  const saveLabels = (o) => { try { localStorage.setItem(LBL_KEY, JSON.stringify(o)); } catch (_) { /* file:// 下可能不能存 */ } };
  const pctOr = (x) => (x == null ? "—" : pct(x));
  const kOr = (x) => (x == null ? "—" : fmt(x, 2));
  const kappaWord = (k) => (k == null ? "" : k >= 0.8 ? "幾乎完全一致" : k >= 0.6 ? "高度一致" : k >= 0.4 ? "中度一致" : k >= 0.2 ? "勉強一致" : "幾乎不一致");

  function matrixTable(m, rowName, colName, hl = []) {
    const labels = Object.keys(m);
    const name = (k) => (k === "non_severe" ? "非嚴重" : SEV[k]?.[0] || k);
    const head = labels.map((k) => `<th class="num">${name(k)}</th>`).join("");
    const body = labels.map((t) => `<tr><td>${name(t)}</td>${labels.map((p) => {
      const cls = t === p ? "mx-diag" : hl.some(([a, b]) => a === t && b === p) ? "mx-hl" : m[t][p] ? "mx-off" : "";
      return `<td class="num ${cls}">${m[t][p]}</td>`;
    }).join("")}</tr>`).join("");
    return `<table class="tbl mx"><thead><tr><th>${rowName} ＼ ${colName}</th>${head}</tr></thead><tbody>${body}</tbody></table>`;
  }

  function metricRow(c) {
    return `<div class="cols" style="grid-template-columns:repeat(4,1fr)">
      <div><div class="kv-k">三級一致率／κ</div><div class="kv-v big">${pctOr(c.agree3)}</div><div class="hint">κ = ${kOr(c.kappa3)}　${kappaWord(c.kappa3)}</div></div>
      <div><div class="kv-k">是否嚴重：一致率／κ</div><div class="kv-v big">${pctOr(c.agree2)}</div><div class="hint">κ = ${kOr(c.kappa2)}　${kappaWord(c.kappa2)}</div></div>
      <div><div class="kv-k">嚴重錯誤召回率</div><div class="kv-v big">${pctOr(c.severe.recall)}</div><div class="hint">${c.severe.tp} / ${c.severe.tp + c.severe.fn} 件抓到</div></div>
      <div><div class="kv-k">嚴重錯誤精確率</div><div class="kv-v big">${pctOr(c.severe.precision)}</div><div class="hint">${c.severe.tp} / ${c.severe.tp + c.severe.fp} 件判對</div></div></div>`;
  }

  function auditSample() {
    const labels = loadLabels();
    const done = A.sample.filter((x) => labels[x.id]).length;
    const seg = (arr, cls) => (arr || []).map(([op, t]) => op === "eq" ? esc(t) : `<span class="${cls}">${esc(t)}</span>`).join("").replace(/\n/g, "<br>");
    const cards = A.sample.map((x, i) => {
      const row = CASES.find((r) => r.id === x.id);
      const draft = row ? seg(row.draftDiff, "d-del") : esc(x.draft);
      const final = row ? seg(row.finalDiff, "d-ins") : esc(x.final);
      const radios = SEV3.map((s) => `<label class="lbl-opt ${labels[x.id] === s ? "on" : ""}"><input type="radio" name="lbl-${x.id}" value="${s}" data-label="${x.id}" ${labels[x.id] === s ? "checked" : ""}> ${SEV[s][0]}</label>`).join("");
      return `<div class="lbl-card ${labels[x.id] ? "done" : ""}" id="lbl-card-${x.id}">
        <div class="lbl-head"><b>第 ${i + 1} / ${A.sample.length} 封</b><span class="muted">${esc(x.id)}</span><div class="lbl-opts">${radios}</div></div>
        <div class="field-label">客戶來信</div><div class="quote">${esc(x.customer)}</div>
        <div class="diff-cols"><div><div class="field-label">agent 草稿</div><div class="diff-box">${draft}</div></div>
        <div><div class="field-label">行員最終版</div><div class="diff-box">${final}</div></div></div></div>`;
    }).join("");
    const actions = `<div class="toolbar"><span class="muted" id="lbl-progress">已標 ${done} / ${A.sample.length}</span>
      <button class="btn sm primary" data-audit="download">下載 human_labels.json</button>
      <button class="btn sm" data-audit="clear">清除標註</button></div>`;
    return container("第 2 層：人工盲標", `
      <div class="alert-inline info" style="margin-top:0">${ICON.info}<div>依你自己的判斷標每封草稿的錯誤等級。<b>畫面不顯示 AI 判定</b>，避免被帶著走。
      嚴重 = 金額、期限、不當承諾、個資等會造成客戶損失或違規的錯；輕微 = 語氣、格式；無錯誤 = 可直接送出。
      標註進度存在這個瀏覽器；標完按「下載」，把檔案放到 <code>data/human_labels.json</code>，再執行 <code>python3 web/build_data.py</code>。</div></div>
      ${cards}`, { count: A.sample.length, desc: `固定種子 ${A.seed} 分層抽樣：全部嚴重 + 8 封輕微 + 8 封無錯（依埋點答案），順序已打亂`, actions });
  }

  function renderAudit() {
    if (!A) { $("#page-audit").innerHTML = header("評估員考核", "") + container("尚無資料", '<div class="muted">請重跑 python3 web/build_data.py。</div>'); return; }
    const l1 = A.layer1, l2 = A.layer2;
    const sec1 = l1 ? container("第 1 層：AI 對埋點答案", `${metricRow(l1)}
      <div class="two" style="margin-top:18px"><div><div class="sub-h">三級混淆矩陣</div><div class="sub-d">列 = 埋點答案（seeded_severity），欄 = AI 判定（eval_results.json）；共 ${l1.n} 件</div>${matrixTable(l1.matrix3, "答案", "AI", [["minor", "none"]])}</div>
      <div><div class="sub-h">只看「是否嚴重」</div><div class="sub-d">升降級引擎實際使用的判定</div>${matrixTable(l1.matrix2, "答案", "AI")}</div></div>
      <div class="alert-inline warning">${ICON.warning}<div>主要差異：<b>${l1.minor_to_none} 件輕微錯誤被 AI 判成無錯</b>（語氣、格式類），所以三級 κ 只有 ${kOr(l1.kappa3)}；但嚴重錯誤 ${l1.severe.tp}/${l1.severe.tp + l1.severe.fn} 全部抓到、沒有誤判，「是否嚴重」的 κ = ${kOr(l1.kappa2)}。
      這就是升降級只看嚴重錯誤的理由：統計規則只依賴 AI 最可靠的那一刀，輕微錯誤的分歧不影響授權。</div></div>`) :
      container("第 1 層：AI 對埋點答案", '<div class="muted">找不到 data/eval_results.json。</div>');

    let sec2r;
    if (!l2) {
      sec2r = container("第 2 層結果：人工對 AI", `<div>${status("pending", "待標註")}　尚無 <code>data/human_labels.json</code>。完成下方標註後重跑 build_data 即會顯示一致率與 κ。</div>`);
    } else {
      const a = l2.vs_ai, h = l2.vs_truth;
      const dis = l2.disagree.length ? `<table class="tbl"><thead><tr><th>案件</th><th>人工</th><th>AI</th></tr></thead><tbody>${l2.disagree.map((d) => `<tr><td><a href="#cases" data-case="${esc(d.id)}">${esc(d.id)}</a></td><td>${sevStatus(d.human)}</td><td>${sevStatus(d.ai)}</td></tr>`).join("")}</tbody></table>` : '<div class="muted">人工與 AI 完全一致。</div>';
      sec2r = container("第 2 層結果：人工對 AI", `${l2.labeled < l2.total ? `<div class="alert-inline warning" style="margin-top:0">${ICON.warning}<div>只標了 ${l2.labeled} / ${l2.total} 封，數字僅供參考。</div></div>` : ""}
        ${metricRow(a)}
        <div class="two" style="margin-top:18px"><div><div class="sub-h">人工 ＼ AI 混淆矩陣</div><div class="sub-d">列 = 人工，欄 = AI</div>${matrixTable(a.matrix3, "人工", "AI", [["minor", "none"]])}</div>
        <div><div class="sub-h">意見不同的案件（${l2.disagree.length}）</div>${dis}
        <div class="hint">對照：人工對埋點答案的三級一致率 ${pctOr(h.agree3)}（κ = ${kOr(h.kappa3)}），是否嚴重 ${pctOr(h.agree2)}（κ = ${kOr(h.kappa2)}）。</div></div></div>`, { count: l2.labeled });
    }

    const breaker = container("評估員熔斷（設計說明，尚未實作）", `
      <table class="tbl"><thead><tr><th>情況</th><th>升等（SPRT）</th><th>降級（CUSUM）</th><th>理由</th></tr></thead><tbody>
      <tr><td>評估員通過考核</td><td>照常</td><td>照常</td><td>—</td></tr>
      <tr class="hl"><td>人工對 AI「是否嚴重」κ &lt; 0.6，或人工判嚴重而 AI 漏判 ≥ 1 件</td><td><b>暫停</b>（不產生升等事件）</td><td>照常，<b>仍立即生效</b></td><td>漏判嚴重錯誤會讓 Λ 往升等方向偏，是危險方向；AI 多判嚴重只會讓降級更早，偏保守，所以降級可以保留</td></tr>
      </tbody></table>
      <div style="padding:14px 16px" class="hint">做法：每期（例如每 200 件）重抽 20 封人工盲標，算出上面的一致率與 κ；未達門檻時，評估員本身降級為「需改善」，直到重新考核通過。門檻 0.6 是 κ「高度一致」的下限，屬於可調參數。</div>`, { flush: true });

    $("#page-audit").innerHTML =
      header("評估員考核", "升降級規則再嚴謹，輸入的錯誤判定也來自 AI 評估員。這頁用兩層考核確認評估員可信：先對埋點答案，再對人工盲標。") +
      sec1 + sec2r + auditSample() + breaker;
  }

  function downloadLabels() {
    const labels = loadLabels();
    const out = { meta: { synthetic: true, bank: "示範銀行", seed: A.seed, labeled_at: new Date().toISOString(),
                          note: "人工盲標結果；標註時未顯示 AI 判定" },
                  labels: A.sample.filter((x) => labels[x.id]).map((x) => ({ id: x.id, severity: labels[x.id] })) };
    const url = URL.createObjectURL(new Blob([JSON.stringify(out, null, 2) + "\n"], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url; a.download = "human_labels.json"; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast(`<b>已下載 ${out.labels.length} 筆標註</b>請放到 data/human_labels.json 後執行 python3 web/build_data.py。`, 4000);
  }

  // ---------- 頁面：AI 行員履歷 ----------
  const AGENT_ID = { inquiry: "AGT-INQ-01", dispute: "AGT-DSP-01" };
  const CAT = { amount_error: "金額錯誤", deadline_error: "期限錯誤", improper_promise: "不當承諾", pii: "個資",
                tone: "語氣", format: "格式", ok: "—", "": "—" };

  function profileCard(t, rows, evs) {
    const c = scorecard(rows, t);
    const g = rows.filter((r) => r.task === t);
    const tev = evs.filter((e) => e.task === t);
    const pend = pendingPromos(evs).find((e) => e.task === t);
    const lock = c.status === "locked";
    const stat = c.level === "A2" ? `CUSUM S ${fmt(c.s)} / h ${CU.h}`
      : lock ? "已鎖定，待主管覆核" : c.status === "capped" ? "已達風險上限"
      : (c.status === "cooldown" || (c.status === "rejected" && c.cool)) ? `冷卻中，剩 ${c.cool} 件`
      : `SPRT Λ ${fmt(c.lam)}（升等 ${G[c.level].upper.toFixed(2)}）`;
    const hist = [`<li><span class="tl-seq">#${g.length ? g[0].seq : "—"}</span>到職，A0 見習</li>`].concat(tev.map((e) => {
      const st = e.type === "promotion" ? (state.approved.has(e.id) ? "已核准" : pend && pend.id === e.id ? "待核准" : "")
        : e.type === "demotion" ? "立即生效" : "";
      const mv = STAY.has(e.type) ? `${EV[e.type]}，留在 ${e.from}` : `${EV[e.type]} ${e.from} → ${e.to}`;
      return `<li class="tl-${e.type}"><span class="tl-seq">#${e.seq}</span>${mv}${st ? `<span class="muted">・${st}</span>` : ""}
        <a href="#events" data-goto-event="${e.id}">${e.id}</a></li>`;
    })).join("");
    const severe = g.filter((r) => r.sev === "severe").slice(-3).reverse();
    const sevList = severe.length ? severe.map((r) => `<tr><td class="num">#${r.seq}</td><td><a href="#cases" data-case="${esc(r.id)}">${esc(r.id)}</a></td>
      <td>${esc(CAT[r.cat] ?? r.cat)}</td><td class="muted">${esc(r.reason)}</td></tr>`).join("")
      : `<tr><td colspan="4" class="muted">無</td></tr>`;
    return `<div class="container profile">
      <div class="container-header"><div><h2>${TL(t)}<span class="cnt">${AGENT_ID[t] || t}</span></h2>
        <div class="desc">客服回信 agent・${D.risk ? `風險 ${esc(D.risk.taskRisk[t] || "—")}・` : ""}${LEVEL[c.level].mode}</div></div>
        <div>${lock ? status("error", "已鎖定") : levelStatus(c.level)}${pend ? `<div class="muted" style="font-size:12px;text-align:right">${pend.to} 待核准</div>` : ""}</div></div>
      <div class="container-body">
        <div class="kv-row">
          <div><div class="kv-k">在職件數</div><div class="kv-v big">${c.cases}</div></div>
          <div><div class="kv-k">嚴重錯誤</div><div class="kv-v big" style="${c.severe ? "color:var(--error)" : ""}">${c.severe}</div><div class="hint">${c.scored ? pct(c.severe / c.scored) : "—"}</div></div>
          <div><div class="kv-k">輕微錯誤</div><div class="kv-v big">${c.minor}</div><div class="hint">不影響等級</div></div>
          <div><div class="kv-k">評估失敗</div><div class="kv-v big">${c.pending}</div><div class="hint">不計入</div></div>
          <div><div class="kv-k">目前狀態</div><div class="kv-v">${stat}</div>${c.retakes && c.level !== "A2" ? `<div class="hint">判不合格 ${c.retakes} 次</div>` : ""}</div>
        </div>
        <div class="two" style="grid-template-columns:2fr 3fr">
          <div><div class="sub-h">經歷</div><ul class="timeline">${hist}</ul></div>
          <div><div class="sub-h">最近的嚴重錯誤</div><table class="tbl"><thead><tr><th class="num">序號</th><th>案件</th><th>類別</th><th>說明</th></tr></thead><tbody>${sevList}</tbody></table></div>
        </div>
      </div></div>`;
  }

  function renderProfile() {
    const rows = rowsUpto(state.n), evs = eventsUpto(state.n);
    $("#page-profile").innerHTML =
      header("AI 行員履歷", `每條任務線一位 AI 行員，第 ${state.n} 件為止的表現與經歷。`) +
      TASKS.map((t) => profileCard(t, rows, evs)).join("");
  }

  // ---------- 頁面：合規對照 ----------
  function renderCompliance() {
    const C = window.COMPLIANCE;
    if (!C) { $("#page-compliance").innerHTML = header("合規對照", "找不到 compliance.js。"); return; }
    const LV = { full: ["success", "有對應機制"], partial: ["warning", "部分呼應"], none: ["stopped", "本 Demo 未涵蓋"] };
    const cnt = (k) => C.ROWS.filter((r) => r.level === k).length;
    const section = (key) => {
      const src = C.SOURCES[key];
      const rows = C.ROWS.filter((r) => r.src === key).map((r) => `<tr>
        <td style="width:22%"><b>${esc(r.ref)}</b><div class="muted" style="font-size:12px;margin-top:4px">${esc(r.req)}</div></td>
        <td>${esc(r.mech)}</td>
        <td style="width:12%">${status(...LV[r.level])}</td>
        <td style="width:16%">${r.links.map(([h, t]) => `<a href="${h}">${esc(t)}</a>`).join("<br>")}</td></tr>`).join("");
      return container(`《${esc(src.title)}》`, `<table class="tbl"><thead><tr><th>原文章節與要點（摘要）</th><th>本系統的對應機制</th><th>對應程度</th><th>網頁上的證據</th></tr></thead><tbody>${rows}</tbody></table>`,
        { flush: true, count: C.ROWS.filter((r) => r.src === key).length,
          desc: `${esc(src.org)}，${esc(src.date)}。出處：<a href="${esc(src.url)}" target="_blank" rel="noopener">${esc(src.urlNote)}</a>` });
    };
    $("#page-compliance").innerHTML =
      header("合規對照", "把系統機制對應到金管會兩份文件的原則與要求，每一列都可以點進網頁上的證據。") +
      `<div class="alert-inline warning">${ICON.warning}<div><b>示意對照，不代表符合或通過任何監理要求。</b>
        「示範銀行」為虛構銀行，資料全部為合成資料。原文章節名稱取自官方文件，要點為摘要改寫，請以原文為準。
        代理 AI 文件目前為諮詢文件，內容可能再修訂。</div></div>` +
      container("對應摘要", `<div class="cols" style="grid-template-columns:repeat(3,1fr)">
        <div><div class="kv-k">有對應機制</div><div class="kv-v big" style="color:var(--success)">${cnt("full")}</div></div>
        <div><div class="kv-k">部分呼應</div><div class="kv-v big" style="color:var(--warning)">${cnt("partial")}</div></div>
        <div><div class="kv-k">本 Demo 未涵蓋</div><div class="kv-v big" style="color:var(--stopped)">${cnt("none")}</div></div></div>`) +
      section("ai") + section("agent");
  }

  // ---------- 提示 ----------
  let toastTimer = null;
  function toast(html, ms = 4500) {
    const el = $("#toast");
    el.innerHTML = html; el.hidden = false;
    el.classList.remove("show"); void el.offsetWidth; el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, ms);
  }

  function onDemotion(e) {
    state.dismissed.delete(e.id);
    state.fresh = e.id;
    state.flashTask = e.task;
    state.pulse = e.id;
    const f = $("#alarm-frame");
    f.classList.remove("on"); void f.offsetWidth; f.classList.add("on");
    if (state.playing) state.holdUntil = Date.now() + 1500;
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  // ---------- 播放 ----------
  function setN(v) {
    v = clamp(Math.round(v), MIN, MAX);
    const prev = state.n;
    if (v === prev) return;
    state.n = v;
    if (v > prev) {
      const crossed = D.events.filter((e) => e.seq > prev && e.seq <= v);
      const demo = crossed.filter((e) => e.type === "demotion").pop();
      const promo = crossed.filter((e) => e.type === "promotion").pop();
      if (demo) onDemotion(demo);
      else if (promo) toast(`<b>${TL(promo.task)} ${promo.from} → ${promo.to}：待主管核准</b>${promo.id}，第 ${promo.seq} 件。核准後生效，L 等級需重新評估。`);
    } else if (state.pulse && !D.events.some((e) => e.id === state.pulse && e.seq <= v)) state.pulse = null;
    render();
  }

  function play() {
    if (state.n >= MAX) setN(MIN);
    state.playing = true;
    $("#btn-play").textContent = "暫停";
    clearInterval(state.timer);
    state.timer = setInterval(() => {
      if (Date.now() < state.holdUntil) return;
      if (state.n >= MAX) return pause();
      setN(state.n + 1);
    }, 1000 / (5 * state.speed));
  }
  function pause() {
    state.playing = false;
    clearInterval(state.timer);
    $("#btn-play").textContent = "播放";
  }
  const toggle = () => (state.playing ? pause() : play());
  const nextEvent = () => { const e = D.events.find((x) => x.seq > state.n); setN(e ? e.seq : MAX); };

  // ---------- 路由與繪製 ----------
  const PAGES = {
    overview: ["總覽", renderOverview], profile: ["AI 行員履歷", renderProfile], cases: ["案件覆核", renderCases], events: ["事件與稽核", renderEvents],
    audit: ["評估員考核", renderAudit], compliance: ["合規對照", renderCompliance], method: ["方法與驗證", renderMethod], params: ["參數設定", renderParams],
  };
  const STATIC = new Set(["method", "params", "audit", "compliance"]);
  const drawn = new Set();

  function render() {
    $("#scrub").value = state.n;
    $("#pos").textContent = state.n;
    $("#nav-events").textContent = eventsUpto(state.n).length;
    document.querySelectorAll(".sidenav a").forEach((a) => a.classList.toggle("active", a.dataset.page === state.page));
    document.querySelectorAll(".page").forEach((p) => p.classList.toggle("active", p.id === "page-" + state.page));
    $("#breadcrumbs").innerHTML = `<span>示範銀行</span><span>AI 代理人治理</span><span class="cur">${PAGES[state.page][0]}</span>`;
    renderFlashbar();
    if (STATIC.has(state.page)) {
      if (!drawn.has(state.page)) { PAGES[state.page][1](); drawn.add(state.page); }
    } else PAGES[state.page][1]();
  }

  function route() {
    const p = location.hash.replace("#", "");
    state.page = PAGES[p] ? p : "overview";
    render();
    window.scrollTo(0, 0);
  }

  function approve(id) {
    state.approved.add(id);
    const e = evById(id);
    toast(`<b>${id} 已由主管核准</b>${TL(e.task)} ${e.to} 生效，請安排 L 等級重新評估。`, 3000);
    render();
  }

  // ---------- 事件繫結 ----------
  document.addEventListener("click", (ev) => {
    if (ev.target.closest("[data-report]")) {
      // 期間 = 第 1 件到目前播放位置；核准狀態用網址帶過去（不寫任何檔案或儲存空間）
      const q = new URLSearchParams({ from: MIN, to: state.n });
      if (state.approved.size) q.set("approved", [...state.approved].join(","));
      window.open("report.html?" + q.toString(), "_blank");
      return;
    }
    const tp = ev.target.closest("[data-tamper]");
    if (tp) { state.tampered = tp.dataset.tamper || null; return renderEvents(); }
    if (ev.target.closest("[data-roi-reset]")) { state.roi = { ...window.ROI.DEFAULTS }; return renderOverview(); }
    const au = ev.target.closest("[data-audit]");
    if (au) {
      if (au.dataset.audit === "download") return downloadLabels();
      if (au.dataset.audit === "clear" && confirm("清除這個瀏覽器裡的全部標註？")) { saveLabels({}); return renderAudit(); }
      return;
    }
    const t = ev.target.closest("[data-approve],[data-case],[data-event],[data-goto-event],[data-dismiss],[data-page-step],[data-next-event]");
    if (!t) return;
    const d = t.dataset;
    if (d.approve) { ev.stopPropagation(); ev.preventDefault(); return approve(d.approve); }
    if (d.gotoEvent) {
      ev.preventDefault(); ev.stopPropagation(); state.selEvent = d.gotoEvent;
      if (state.page === "events") render(); else location.hash = "#events";
      return;
    }
    if (d.dismiss) { state.dismissed.add(d.dismiss); return renderFlashbar(); }
    if (d.pageStep) { state.casePage += +d.pageStep; return renderCases(); }
    if ("nextEvent" in d) return nextEvent();
    if (d.case) {
      ev.preventDefault(); state.selCase = d.case;
      if (state.page !== "cases") { location.hash = "#cases"; return; }
      return renderCases();
    }
    if (d.event) { ev.preventDefault(); state.selEvent = d.event; return renderEvents(); }
  });
  document.addEventListener("input", (ev) => {
    const rk = ev.target.dataset.roi;
    if (rk) {
      const scale = +ev.target.dataset.scale;
      state.roi[rk] = ev.target.value === "" ? window.ROI.DEFAULTS[rk] : (scale ? +ev.target.value / scale : +ev.target.value);
      state.roi = window.ROI.normalize(state.roi);
      $("#roi-result").innerHTML = roiResult(rowsUpto(state.n), eventsUpto(state.n));
      return;
    }
    if (ev.target.dataset.filter !== "q") return;
    state.filters.q = ev.target.value; state.casePage = 0; renderCases();
  });
  document.addEventListener("change", (ev) => {
    const id = ev.target.dataset.label;
    if (id) {
      const labels = loadLabels();
      labels[id] = ev.target.value;
      saveLabels(labels);
      const card = document.getElementById("lbl-card-" + id);
      card.classList.add("done");
      card.querySelectorAll(".lbl-opt").forEach((l) => l.classList.toggle("on", l.querySelector("input").checked));
      $("#lbl-progress").textContent = `已標 ${A.sample.filter((x) => labels[x.id]).length} / ${A.sample.length}`;
      return;
    }
    const k = ev.target.dataset.filter;
    if (!k || k === "q") return;
    state.filters[k] = ev.target.type === "checkbox" ? ev.target.checked : ev.target.value;
    state.casePage = 0; renderCases();
  });
  $("#btn-play").onclick = toggle;
  $("#btn-reset").onclick = () => { pause(); state.pulse = null; setN(MIN); };
  $("#btn-prev").onclick = () => setN(state.n - 1);
  $("#btn-next").onclick = () => setN(state.n + 1);
  $("#btn-next-event").onclick = nextEvent;
  $("#speed").onchange = (e) => { state.speed = +e.target.value; if (state.playing) play(); };
  const scrub = $("#scrub");
  scrub.min = MIN; scrub.max = MAX;
  scrub.oninput = (e) => setN(+e.target.value);
  $("#pos-max").textContent = MAX;
  $("#source").textContent = `${D.meta.source} · preset ${D.meta.preset}`;

  document.addEventListener("keydown", (ev) => {
    if (["INPUT", "SELECT", "TEXTAREA"].includes(ev.target.tagName)) return;
    if (ev.key === "ArrowRight") setN(state.n + 1);
    else if (ev.key === "ArrowLeft") setN(state.n - 1);
    else if (ev.key === " ") { ev.preventDefault(); toggle(); }
    else if (ev.key === "Home") $("#btn-reset").click();
    else if (ev.key === "e" || ev.key === "E") nextEvent();
  });
  window.addEventListener("hashchange", route);

  // 網址可帶 ?n=158 直接跳到第 158 件（錄影用）
  // 網址加 ?tamper=E04 直接顯示竄改示範（錄影用）
  state.tampered = new URLSearchParams(location.search).get("tamper") || null;
  const qn = +new URLSearchParams(location.search).get("n");
  if (qn) state.n = clamp(qn, MIN, MAX);
  route();
})();
