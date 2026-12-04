"""Dashboard 的 Altair 圖：Λ 走勢、S 走勢、等級時間軸。"""
import altair as alt
import pandas as pd

TASK_COLOR = {"inquiry": "#257de0", "dispute": "#f47230"}
EVENT_COLOR = {"promotion": "#008a17", "demotion": "#ec4647", "sprt_rejected": "#666666", "sprt_locked": "#8a1c14", "reset": "#6b3fa0"}
RULE_COLOR = "#666666"
FONT = "PingFang TC, Heiti TC, Noto Sans CJK TC, Microsoft JhengHei, sans-serif"


def _x(max_seq):
    return alt.X("seq:Q", title="案件序號", scale=alt.Scale(domain=[1, max_seq], nice=False))


def _cfg(chart):
    return (chart.configure(font=FONT)
            .configure_axis(gridColor="#ececec", labelColor="#666666", titleColor="#444444")
            .configure_view(stroke=None)
            .configure_legend(orient="top", title=None, labelColor="#444444"))


def _events_layer(d, y_field, max_seq):
    ev = d[d["event_type"].notna()].copy()
    if ev.empty:
        return None
    ev["事件"] = ev["event_type"].map({"promotion": "升等", "demotion": "降級",
                                       "sprt_rejected": "判定不合格", "sprt_locked": "重考用完・鎖定", "reset": "重大變更・重置"})
    return alt.Chart(ev).mark_point(size=150, filled=True, stroke="white", strokeWidth=2).encode(
        x=_x(max_seq), y=f"{y_field}:Q",
        color=alt.Color("事件:N", scale=alt.Scale(
            domain=["升等", "降級", "判定不合格", "重考用完・鎖定", "重大變更・重置"],
            range=[EVENT_COLOR["promotion"], EVENT_COLOR["demotion"], EVENT_COLOR["sprt_rejected"],
                   EVENT_COLOR["sprt_locked"], EVENT_COLOR["reset"]])),
        tooltip=[alt.Tooltip("event_id:N", title="事件"), alt.Tooltip("seq:Q", title="序號"),
                 alt.Tooltip("event_note:N", title="說明")],
    )


def _rule(value, label, color=RULE_COLOR):
    base = pd.DataFrame({"y": [value], "label": [label]})
    rule = alt.Chart(base).mark_rule(strokeDash=[6, 4], color=color, strokeWidth=1.5).encode(y="y:Q")
    text = alt.Chart(base).mark_text(align="left", dx=4, dy=-7, color=color, fontSize=11).encode(
        x=alt.value(0), y="y:Q", text="label:N")
    return rule + text


def lambda_chart(df_task: pd.DataFrame, upper: float, lower: float, max_seq: int):
    """SPRT Λ 走勢：只畫 A0、A1 的案件（A2 不跑 SPRT）。"""
    seg = (df_task["level_before"] != df_task["level_before"].shift()).cumsum()
    d = df_task.assign(segment=seg)
    d = d[d["level_before"].isin(["A0", "A1"])].copy()  # 每段等級各畫一條，A2 期間斷開
    task = df_task["task_type"].iloc[0] if len(df_task) else "inquiry"
    line = alt.Chart(d).mark_line(strokeWidth=2, color=TASK_COLOR.get(task, "#257de0"),
                                  point=alt.OverlayMarkDef(size=14)).encode(
        x=_x(max_seq), y=alt.Y("sprt_lambda:Q", title="SPRT Λ",
                               scale=alt.Scale(domain=[lower - 0.6, upper + 0.6])),
        detail="segment:N",
        tooltip=[alt.Tooltip("seq:Q", title="序號"), alt.Tooltip("case_id:N", title="案件"),
                 alt.Tooltip("level_before:N", title="等級"),
                 alt.Tooltip("severity:N", title="嚴重度"),
                 alt.Tooltip("sprt_lambda:Q", title="Λ", format=".3f")],
    )
    layers = [_rule(upper, f"升等門檻 {upper:.3f}", EVENT_COLOR["promotion"]),
              _rule(lower, f"不合格門檻 {lower:.3f}"), line]
    ev = _events_layer(d, "sprt_lambda", max_seq)
    if ev is not None:
        layers.append(ev)
    return _cfg(alt.layer(*layers).properties(height=260))


def cusum_chart(df_task: pd.DataFrame, h: float, max_seq: int):
    """CUSUM S 走勢：只畫 A2 的案件。"""
    d = df_task[df_task["level_before"] == "A2"].copy()
    line = alt.Chart(d).mark_line(strokeWidth=2, color="#6a4ce2",
                                  point=alt.OverlayMarkDef(size=14)).encode(
        x=_x(max_seq), y=alt.Y("cusum_s:Q", title="CUSUM S", scale=alt.Scale(domain=[0, h + 1])),
        tooltip=[alt.Tooltip("seq:Q", title="序號"), alt.Tooltip("case_id:N", title="案件"),
                 alt.Tooltip("severity:N", title="嚴重度"),
                 alt.Tooltip("cusum_s:Q", title="S", format=".3f")],
    )
    layers = [_rule(h, f"降級門檻 h={h:g}", EVENT_COLOR["demotion"]), line]
    ev = _events_layer(d, "cusum_s", max_seq)
    if ev is not None:
        layers.append(ev)
    return _cfg(alt.layer(*layers).properties(height=220))


def level_chart(df: pd.DataFrame, max_seq: int):
    """兩條任務線的等級時間軸（階梯圖）。"""
    d = df.copy()
    d["level_num"] = d["level_after"].map({"A0": 0, "A1": 1, "A2": 2})
    color = alt.Color("task_label:N", title=None, scale=alt.Scale(
        domain=["一般詢問", "爭議處理"], range=[TASK_COLOR["inquiry"], TASK_COLOR["dispute"]]))
    line = alt.Chart(d).mark_line(interpolate="step-after", strokeWidth=2.5).encode(
        x=_x(max_seq),
        y=alt.Y("level_num:Q", title="等級", scale=alt.Scale(domain=[-0.2, 2.3]),
                axis=alt.Axis(values=[0, 1, 2],
                              labelExpr="['A0 見習','A1 逐筆覆核','A2 抽查'][datum.value]")),
        color=color,
        tooltip=[alt.Tooltip("task_label:N", title="任務"), alt.Tooltip("seq:Q", title="序號"),
                 alt.Tooltip("level_after:N", title="等級")],
    )
    ev = d[d["event_type"].isin(["promotion", "demotion"])].copy()
    layers = [line]
    if not ev.empty:
        ev["事件"] = ev["event_type"].map({"promotion": "升等", "demotion": "降級"})
        layers.append(alt.Chart(ev).mark_point(size=160, filled=True, stroke="white",
                                               strokeWidth=2).encode(
            x=_x(max_seq), y="level_num:Q",
            shape=alt.Shape("事件:N", scale=alt.Scale(domain=["升等", "降級"],
                                                     range=["triangle-up", "triangle-down"])),
            color=color,
            tooltip=[alt.Tooltip("event_id:N", title="事件"),
                     alt.Tooltip("event_note:N", title="說明")]))
    return _cfg(alt.layer(*layers).properties(height=220))
