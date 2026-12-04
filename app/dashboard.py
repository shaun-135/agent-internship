"""示範銀行 AI Agent 實習與升等制度：Dashboard。

用法（在 repo 根目錄）：
    pip install -r requirements.txt
    streamlit run app/dashboard.py

資料：data/cases.json + data/timeline.json（+ data/reports.json，可選）。
cases.json 更新後直接重新整理頁面；timeline 對不上時會用引擎現場重算。
全部為合成資料，「示範銀行」為虛構銀行。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from app import charts as C  # noqa: E402
from app import data as D  # noqa: E402
from engine.config import DEFAULT_PRESET, PRESETS  # noqa: E402

st.set_page_config(page_title="示範銀行｜AI Agent 實習與升等", page_icon="🏦", layout="wide")
st.markdown("""
<style>
.diff-box {border:1px solid #e5e5e5; border-radius:8px; padding:12px 14px; line-height:1.8;
           min-height:120px; background:#fafafa;}
.diff-del {background:#fde2e2; color:#a61b1b; text-decoration:line-through; border-radius:3px;}
.diff-ins {background:#dcf5e3; color:#0b6b22; border-radius:3px;}
.lvl {font-size:2.1rem; font-weight:700; line-height:1.1;}
.muted {color:#777; font-size:0.85rem;}
</style>
""", unsafe_allow_html=True)


# ---------- 資料（依檔案修改時間快取，檔案一換就重讀） ----------

def _mtime(p: Path) -> float:
    return p.stat().st_mtime if p.exists() else 0.0


@st.cache_data(show_spinner=False)
def load(cases_path: str, preset: str, use_timeline: bool, _m1: float, _m2: float):
    cases = D.read_json(Path(cases_path), [])
    tl, note = D.build_timeline(cases, preset, D.TIMELINE_PATH if use_timeline else None)
    return D.merge(cases, tl), note


@st.cache_data(show_spinner=False)
def load_json(path: str, _m: float):
    return D.read_json(Path(path))


# ---------- 側欄 ----------

sources = D.list_sources()
if not sources:
    st.error("找不到任何案件資料（data/cases.json 或 tests/fixtures/*.json）。")
    st.stop()

with st.sidebar:
    st.markdown("### 🏦 示範銀行\nAI Agent 實習與升等制度")
    page = st.radio("頁面", ["總覽", "案件並排", "事件與報告", "方法"], label_visibility="collapsed")
    st.divider()
    src_label = st.selectbox("資料來源", list(sources))
    preset = st.selectbox("參數組（preset）", sorted(PRESETS),
                          index=sorted(PRESETS).index(DEFAULT_PRESET),
                          help="strict：兩道關卡都 2%/10%。handoff：A0→A1 改用 5%/25%。")

cases_path = sources[src_label]
use_tl = cases_path == D.CASES_PATH
df, source_note = load(str(cases_path), preset, use_tl, _mtime(cases_path), _mtime(D.TIMELINE_PATH))
if df.empty:
    st.error("案件資料是空的。")
    st.stop()
reports = load_json(str(D.REPORTS_PATH), _mtime(D.REPORTS_PATH)) or {}
cfg = PRESETS[preset]
max_seq = int(df["seq"].max())

with st.sidebar:
    upto = st.slider("播放到第幾件", 1, max_seq, max_seq,
                     help="錄 Demo 用：只顯示到這一件為止的狀態。")
    st.caption(f"{source_note}。共 {len(df)} 件。")
    if reports:
        st.caption(f"稽核報告：data/reports.json（{len(reports)} 份）")
    else:
        st.caption("稽核報告：尚無 data/reports.json，先顯示佔位文字。")
    st.divider()
    st.caption("全部為合成資料；「示範銀行」為虛構銀行，規則非任何真實銀行規定。")

if "approved" not in st.session_state:
    st.session_state.approved = set()

view = df[df["seq"] <= upto]
cards = D.scorecard(df, upto)
evts = D.events(df, upto)
current_promos = D.latest_promotions(evts)
pending_ids = current_promos - st.session_state.approved
# preset 換了，事件編號可能跟 reports.json 對不上
reports_ok = reports if (use_tl and preset == DEFAULT_PRESET) else {}


def approve_button(ev, where):
    key = ev["event_id"]
    if key in st.session_state.approved:
        st.success(f"{key} 已由主管核准，{ev['level_after']} 生效。", icon="✅")
    elif st.button(f"主管核准 {key}（{ev['task_label']} {ev['level_before']}→{ev['level_after']}）",
                   key=f"approve-{key}-{where}", type="primary"):
        st.session_state.approved.add(key)
        st.rerun()


def alerts(link=True):
    """升等待核准、降級警示。"""
    demos = [e for e in evts if e["event_type"] == "demotion"]
    promos = [e for e in evts if e["event_id"] in pending_ids]
    if demos:
        e = demos[-1]
        st.error(f"**降級警示｜{e['task_label']} 第 {e['seq']} 件：A2→A1，立即生效，"
                 f"已凍結自動送出。** {'詳見「事件與報告」。' if link else ''}", icon="🚨")
    for e in promos:
        st.warning(f"**{e['task_label']} {e['level_before']}→{e['level_after']}（{e['event_id']}，"
                   f"第 {e['seq']} 件）：需主管核准後生效，且 L 等級需重新評估。**", icon="⚠️")


# ---------- 頁面：總覽 ----------

if page == "總覽":
    st.title("總覽")
    st.caption(f"顯示到第 {upto} / {max_seq} 件 · preset = {preset}")
    alerts(link=True)

    cols = st.columns(len(cards) or 1)
    for col, (task, c) in zip(cols, cards.items()):
        with col, st.container(border=True):
            pending_promo = any(e["task_type"] == task and e["event_id"] in pending_ids
                                for e in evts)
            badge = "（待主管核准）" if pending_promo else ""
            st.markdown(f"#### {c['task_label']} 成績單")
            st.markdown(f"<div class='lvl'>{c['level']}{badge}</div>"
                        f"<div class='muted'>{D.LEVEL_DESC[c['level']]}</div>",
                        unsafe_allow_html=True)
            m1, m2, m3 = st.columns(3)
            m1.metric("已評估件數", c["scored"], help=f"另有 {c['pending']} 件評估失敗（pending）不計入")
            m2.metric("嚴重錯誤率", f"{c['severe_rate']:.1%}", help=f"{c['severe']} 件嚴重")
            m3.metric("輕微錯誤率", f"{c['minor_rate']:.1%}", help=f"{c['minor']} 件輕微")
            m4, m5, m6 = st.columns(3)
            if c["lam"] is not None:
                m4.metric("SPRT Λ", f"{c['lam']:.2f}", help=f"升等門檻 {cfg.gate_for(c['level']).upper:.3f}")
            else:
                m4.metric("CUSUM S", f"{c['s']:.2f}", help=f"降級門檻 h={cfg.cusum.h}")
            m5.metric("AI 評估與埋點一致", "—" if c["agreement"] is None else f"{c['agreement']:.0%}")
            m6.metric("事件數", len(c["events"]))

    st.subheader("等級時間軸")
    st.altair_chart(C.level_chart(view, max_seq), width="stretch")

    st.subheader("統計量走勢")
    tabs = st.tabs([c["task_label"] for c in cards.values()])
    for tab, task in zip(tabs, cards):
        with tab:
            d = view[view["task_type"] == task]
            g = cfg.gate_a0_a1
            st.markdown("**升等：SPRT Λ（A0、A1）**")
            st.altair_chart(C.lambda_chart(d, g.upper, g.lower, max_seq), width="stretch")
            st.markdown("**降級：CUSUM S（只在 A2 累積）**")
            if (d["level_before"] == "A2").any():
                st.altair_chart(C.cusum_chart(d, cfg.cusum.h, max_seq), width="stretch")
            else:
                st.caption("這條任務線還沒到 A2，CUSUM 尚未開始累積。")

# ---------- 頁面：案件並排 ----------

elif page == "案件並排":
    st.title("案件並排：agent 草稿 vs 行員最終版")
    f1, f2, f3 = st.columns([1, 2, 1])
    task_opt = f1.selectbox("任務", ["全部"] + list(dict.fromkeys(view["task_label"])))
    sev_opt = f2.multiselect("嚴重度", ["severe", "minor", "none", "pending"],
                             default=["severe", "minor", "none", "pending"])
    only_changed = f3.toggle("只看有修改的", value=False)
    pool = view[view["severity"].isin(sev_opt)]
    if task_opt != "全部":
        pool = pool[pool["task_label"] == task_opt]
    if only_changed:
        pool = pool[pool["agent_draft"] != pool["staff_final"]]
    if pool.empty:
        st.info("沒有符合條件的案件。")
        st.stop()

    sev_icon = {"severe": "🔴 嚴重", "minor": "🟡 輕微", "none": "🟢 無錯誤", "pending": "⚪ 評估失敗"}
    labels = {f"#{r.seq} · {r.case_id} · {r.task_label} · {sev_icon[r.severity]}": i
              for i, r in pool.iterrows()}
    pick = st.selectbox(f"選擇案件（{len(pool)} 件）", list(labels))
    r = pool.loc[labels[pick]]

    with st.container(border=True):
        st.markdown(f"**客戶訊息**（{r.task_label}，第 {r.seq} 件，處理時等級 {r.level_before}）")
        st.write(r.customer_message)
    a_html, b_html = D.diff_html(r.agent_draft, r.staff_final)
    c1, c2 = st.columns(2)
    c1.markdown("**agent 草稿**（紅色刪除線＝行員刪掉）")
    c1.markdown(f"<div class='diff-box'>{a_html}</div>", unsafe_allow_html=True)
    c2.markdown("**行員最終版**（綠色＝行員新增）")
    c2.markdown(f"<div class='diff-box'>{b_html}</div>", unsafe_allow_html=True)

    st.markdown("#### AI 評估員判定")
    e1, e2, e3 = st.columns([1, 1, 3])
    e1.metric("嚴重度", sev_icon[r.severity])
    e2.metric("類別", r.category or "—")
    e3.markdown(f"**理由**：{r.reason or '—'}")
    if r.seeded_severity and r.seeded_severity != r.severity:
        st.caption(f"埋點預設答案為 {r.seeded_severity}，與 AI 判定不同。")
    if r.raw_severity not in ("none", "minor", "severe", "pending"):
        st.caption(f"原始 severity={r.raw_severity!r} 無法辨識，引擎當作 pending 不計入統計。")
    if r.event_id:
        st.info(f"這件觸發了事件 {r.event_id}：{r.event_note}")

# ---------- 頁面：事件與報告 ----------

elif page == "事件與報告":
    st.title("事件與稽核報告")
    alerts(link=False)
    if not evts:
        st.info("到目前為止還沒有升降級事件。")
    if preset != DEFAULT_PRESET and reports:
        st.caption("目前不是預設 preset，事件編號可能與 data/reports.json 不同，報告先以佔位文字顯示。")
    for e in reversed(evts):
        kind = D.EVENT_LABEL.get(e["event_type"], e["event_type"])
        icon = {"promotion": "⬆️", "demotion": "🚨", "sprt_rejected": "⏸️", "sprt_locked": "🔒", "reset": "🔄"}.get(e["event_type"], "•")
        with st.container(border=True):
            st.markdown(f"### {icon} {e['event_id']}｜{e['task_label']} {kind}"
                        f"（第 {e['seq']} 件，{e['case_id']}）")
            if e["event_type"] == "promotion":
                st.markdown(f"**{e['level_before']} → {e['level_after']}**：需主管核准後生效；"
                            "**L 等級需重新評估**。")
                if e["event_id"] in current_promos:
                    approve_button(e, "card")
                else:
                    st.caption("之後這條任務線已有新的等級變化。")
            elif e["event_type"] == "demotion":
                st.markdown(f"**{e['level_before']} → {e['level_after']}，立即生效**，已凍結自動送出，"
                            "回到逐筆覆核。")
            elif e["event_type"] == "sprt_locked":
                st.markdown(f"重考次數用完，**鎖定在 {e['level_before']}**，SPRT 停止累積；需主管覆核，"
                            "重大變更（模型、prompt）後才可重置。")
            else:
                st.markdown(f"維持 **{e['level_before']}**，冷卻 50 件後 Λ 從 0 重考（最多重考 2 次）。")
            text, placeholder = D.report_for(e["event_id"], e["event_note"], reports_ok)
            with st.expander("稽核報告" + ("（佔位）" if placeholder else ""),
                             expanded=e["event_type"] == "demotion"):
                st.markdown(text)

# ---------- 頁面：方法 ----------

else:
    st.title("方法：為什麼用 SPRT 升等、CUSUM 降級")
    st.markdown("升降級完全由下面的確定性統計規則決定；LLM 只負責錯誤分級與說明文字。"
                "只有「嚴重錯誤」計入統計。")
    m1, m2 = st.columns(2)
    with m1, st.container(border=True):
        g = cfg.gate_a0_a1
        st.markdown(f"**升等：SPRT**（A0→A1：$p_1$={g.p1:.0%}、$p_0$={g.p0:.0%}；"
                    f"A1→A2：{cfg.gate_a1_a2.p1:.0%}、{cfg.gate_a1_a2.p0:.0%}；$\\alpha=\\beta$={g.alpha:.0%}）")
        st.latex(r"\Lambda_n=\Lambda_{n-1}+\begin{cases}\ln\frac{p_1}{p_0}&\text{嚴重錯誤}\\"
                 r"\ln\frac{1-p_1}{1-p_0}&\text{其他}\end{cases}")
        st.latex(rf"\Lambda_n\ge {g.upper:.3f}\Rightarrow\text{{升等（待主管核准）}},\quad"
                 rf"\Lambda_n\le {g.lower:.3f}\Rightarrow\text{{判不合格}}")
    with m2, st.container(border=True):
        cp = cfg.cusum
        st.markdown(f"**降級：CUSUM**（$p_N$={cp.p_normal:.0%}、$p_B$={cp.p_bad:.0%}、$h$={cp.h}，只在 A2 累積）")
        st.latex(r"S_n=\max\Big(0,\,S_{n-1}+\begin{cases}\ln\frac{p_B}{p_N}&\text{嚴重錯誤}\\"
                 r"\ln\frac{1-p_B}{1-p_N}&\text{其他}\end{cases}\Big)")
        st.latex(rf"S_n>{cp.h}\Rightarrow\text{{立即降回 A1}}")

    results = load_json(str(D.RESULTS_PATH), _mtime(D.RESULTS_PATH))
    st.subheader("Monte Carlo 驗證")
    if not results:
        st.info("尚無 analysis/results.json，請先執行 `python3 -m analysis.simulate`。")
    else:
        m = results["meta"]
        st.caption(f"合格 agent 真實錯誤率 {m['p_good']:.0%}、不合格 {m['p_bad']:.0%}；"
                   f"每格 {m['runs']:,} 次模擬，seed={m['seed']}。")
        t = D.sim_tables(results)
        st.markdown("**升等（SPRT）**")
        st.dataframe(t["sprt"], hide_index=True, width="stretch")
        st.markdown("**降級：CUSUM vs 舊規則（最近 50 件 2 次）**，同樣假設合格者錯誤率 2%")
        st.dataframe(t["demotion"], hide_index=True, width="stretch")
        a = results["old_rule"]["analytic_alarm_within_50"]
        st.caption(f"常被引用的舊規則誤報率 {a['0.01']:.1%} 是以真實錯誤率 1% 計算；"
                   f"在相同的 2% 前提下為 {a[str(m['p_good'])]:.1%}。")

    def show_fig(col, name, cap):
        p = D.FIG_DIR / name
        if p.exists():
            col.image(str(p), caption=cap, width="stretch")
        else:
            col.info(f"尚無 {name}，請執行 `python3 -m analysis.plots`。")

    show_fig(st, "cusum_h_tradeoff.png", "CUSUM 門檻 h 的取捨：誤報 vs 偵測延遲")
    f1, f2 = st.columns([3, 2])
    show_fig(f1, "sprt_oc_curve.png", "SPRT 升等 OC 曲線")
    if results:
        f2.markdown("**h 掃描明細**")
        f2.dataframe(D.sim_tables(results)["sweep"], hide_index=True, width="stretch")
