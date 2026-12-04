"""替 data/timeline.json 的升等、降級、判不合格、鎖定事件產生稽核報告（合成資料）。

用法（在 repo 根目錄）：
    python -m reports.generate_reports              # 產生（已產生且指紋相同的事件會跳過）
    python -m reports.generate_reports --dry-run    # 只印模板報告，不寫檔、不呼叫 Bedrock
    python -m reports.generate_reports --force      # 全部重產
    其他：--model ID、--region R、--preset NAME
    python -m reports.generate_reports --debug-event E03   # 只對一個事件呼叫一次 Bedrock，印原始回傳，不寫檔
    python -m reports.generate_reports --only E03,E05      # 只重產指定事件，其他維持不動

- 只讀 data/timeline.json（主線）與 data/cases.json；不讀 data/demo_reset_timeline.json。
- 所有數字由程式從資料算出，模型只負責把事實寫成公文；模型輸出沒通過檢查就改存模板報告。
- 輸出 data/reports.json（事件 id → 一段純文字，見 docs/contract.md §3），
  中繼資料（指紋、模型產生／模板備案、備案原因）存 reports/reports_meta.json。
- Bedrock：region us-west-2、model us.anthropic.claude-sonnet-5、不傳 temperature；
  每秒最多 1 次請求（含重試），失敗重試一次。憑證只走 boto3 預設來源（CLI 臨時憑證或環境變數）。
- Windows 終端機若出現亂碼：$env:PYTHONIOENCODING = "utf-8"
"""
from __future__ import annotations

import argparse
import dataclasses
import difflib
import hashlib
import importlib.util
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import engine.config as engine_config  # noqa: E402
from engine.config import DEFAULT_PRESET, LEVELS, PRESETS  # noqa: E402
from engine.run import TASK_LABEL  # noqa: E402

try:  # botocore 只在真的呼叫 Bedrock 時需要；測試用 mock 也能跑
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
except ImportError:  # pragma: no cover
    class BotoCoreError(Exception):
        pass

    class NoCredentialsError(BotoCoreError):
        pass

    class ClientError(Exception):
        response: dict = {}


def _load_task_rules() -> dict:
    try:
        from evaluator.generate_data import TASK_RULES
        return TASK_RULES
    except ImportError:
        spec = importlib.util.spec_from_file_location(
            "_generate_data", ROOT / "evaluator" / "generate_data.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.TASK_RULES


TASK_RULES = _load_task_rules()

DATA_DIR = ROOT / "data"
META_PATH = ROOT / "reports" / "reports_meta.json"
TIMELINE_FILE = "timeline.json"   # 唯一的 timeline 來源
CASES_FILE = "cases.json"
REPORTS_FILE = "reports.json"

DEFAULT_MODEL = "us.anthropic.claude-sonnet-5"
DEFAULT_REGION = "us-west-2"
MIN_INTERVAL = 1.05   # 秒；兩次 Bedrock 請求（含重試）至少相隔這麼久
MAX_TOKENS = 4000     # inferenceConfig 只傳這一項；此模型先輸出推理區塊，推理也算在上限內

SUPPORTED_EVENT_TYPES = ("promotion", "demotion", "sprt_rejected", "sprt_locked")
SPRT_EVENT_TYPES = ("promotion", "sprt_rejected", "sprt_locked")
VALID_SEVERITY = ("none", "minor", "severe", "pending")
NOT_COUNTED_STATUS = ("cooldown", "capped")

TITLE = {"promotion": "【升等報告】", "demotion": "【降級報告】",
         "sprt_rejected": "【判定不合格報告】", "sprt_locked": "【鎖定報告】"}
EVENT_LABEL = {"promotion": "升等", "demotion": "降級",
               "sprt_rejected": "判定不合格", "sprt_locked": "鎖定"}
HEADINGS = ("一、發生事項", "二、依據", "三、風險評估與建議", "四、主管核准檢查清單")
REVIEW_HEADING = "四、主管覆核清單"  # 降級事件的第四節標題


def headings_for(event_type: str) -> tuple:
    return HEADINGS[:3] + (REVIEW_HEADING,) if event_type == "demotion" else HEADINGS


SYNTH_NOTICE = "本報告為合成資料，示範銀行為虛構銀行。"
UNAVAILABLE = "無法計算"

# 錯誤類別與評估等級的中文名稱：報告、事實檢查、模型 prompt 都用這一份
CATEGORY_LABEL = {"deadline_error": "期限錯誤", "improper_promise": "不當承諾", "amount_error": "金額錯誤",
                  "fact_error": "事實錯誤", "pii": "洩漏個資", "tone": "語氣", "format": "格式"}
SEVERITY_LABEL = {"none": "無錯", "minor": "輕微", "severe": "嚴重", "pending": "待人工確認"}
LABEL_GUIDE = "、".join(f"{k}→{v}" for k, v in {**CATEGORY_LABEL, **SEVERITY_LABEL}.items())
CODE_RE = re.compile(r"(?<![A-Za-z_])("
                     + "|".join(sorted(map(re.escape, [*CATEGORY_LABEL, *SEVERITY_LABEL]), key=len, reverse=True))
                     + r")(?![A-Za-z_])")


def cat_label(code) -> str:
    code = (code or "").strip()
    if code in ("", "ok", "未分類"):
        return "未分類"
    return CATEGORY_LABEL.get(code, code)


def sev_label(sev) -> str:
    return SEVERITY_LABEL.get(sev, sev)

FATAL_CODES = {"AccessDeniedException", "UnrecognizedClientException", "ValidationException",
               "ResourceNotFoundException", "ExpiredTokenException"}

MARKDOWN_TOKENS = ("#", "**", "|", "```")
NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
LEVEL_RE = re.compile(r"(?<![A-Za-z0-9])A[0-3](?![0-9])")

FINGERPRINT_ROW_FIELDS = ("case_id", "seq", "task_type", "level_before", "level_after",
                          "sprt_lambda", "cusum_s", "sprt_status", "cooldown_left", "retakes_used")
# event 只取 type 與 note；hash / prev_hash 不列入（前面任一事件改字，後面的 hash 全部會變）

SOURCE_LABEL = {"model": "模型產生", "template": "模板備案"}


# ---------------------------------------------------------------- 輸入

@dataclass(frozen=True)
class Thresholds:
    gate_upper: dict
    gate_lower: dict
    cusum_h: float


@dataclass(frozen=True)
class RetestView:
    cooldown: int
    max_retakes: int | None


@dataclass(frozen=True)
class Inputs:
    timeline: list
    cases_by_id: dict
    cases_sorted: list
    preset: str
    thresholds: Thresholds
    retest: RetestView
    task_label: dict
    task_rules: dict
    task_risk: dict


def _read_json(path: Path, what: str):
    if not path.exists():
        raise SystemExit(f"找不到{what}：{path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise SystemExit(f"{what}不是合法的 JSON：{path}（{e}）")


def thresholds_for(cfg) -> Thresholds:
    below = [lv for lv in LEVELS if lv != "A2"]
    return Thresholds(
        gate_upper={lv: cfg.gate_for(lv).upper for lv in below},
        gate_lower={lv: cfg.gate_for(lv).lower for lv in below},
        cusum_h=cfg.cusum.h,
    )


def retest_view(cfg) -> RetestView:
    retest = getattr(cfg, "retest", None)
    return RetestView(cooldown=getattr(retest, "cooldown", 50),
                      max_retakes=getattr(retest, "max_retakes", 2))


def task_risk_map() -> dict:
    raw = getattr(engine_config, "TASK_RISK", None)
    return dict(raw) if isinstance(raw, Mapping) else {}


def load_inputs(data_dir: Path, preset: str) -> Inputs:
    timeline = _read_json(data_dir / TIMELINE_FILE, " timeline 檔")
    cases = _read_json(data_dir / CASES_FILE, "案件檔")
    if not isinstance(timeline, list):
        raise SystemExit(f"timeline 檔格式錯誤（應為陣列）：{data_dir / TIMELINE_FILE}")
    if not isinstance(cases, list):
        raise SystemExit(f"案件檔格式錯誤（應為陣列）：{data_dir / CASES_FILE}")
    cases_by_id = {c["id"]: c for c in cases}
    for row in timeline:
        if row.get("case_id") not in cases_by_id:
            ev = row.get("event") or {}
            where = f"（事件 {ev.get('id')}）" if ev else ""
            raise SystemExit(f"timeline 的案件 {row.get('case_id')}{where} 在案件檔裡找不到")
    cfg = PRESETS[preset]
    return Inputs(
        timeline=sorted(timeline, key=lambda r: r["seq"]),
        cases_by_id=cases_by_id,
        cases_sorted=sorted(cases, key=lambda c: c["seq"]),
        preset=preset,
        thresholds=thresholds_for(cfg),
        retest=retest_view(cfg),
        task_label=dict(TASK_LABEL),
        task_rules=dict(TASK_RULES),
        task_risk=task_risk_map(),
    )


# ---------------------------------------------------------------- 純函式：事實計算

def classify_event(row: dict):
    """None：這列沒有事件；否則回傳 (kind, event_id, event_type)，kind 為 supported / unsupported。"""
    ev = row.get("event")
    if not ev:
        return None
    if not isinstance(ev, Mapping):
        return ("unsupported", None, ev)
    etype = ev.get("type")
    kind = "supported" if isinstance(etype, str) and etype in SUPPORTED_EVENT_TYPES else "unsupported"
    return (kind, ev.get("id"), etype)


def effective_severity(case: dict) -> str:
    raw = (case.get("eval") or {}).get("severity")
    sev = raw.strip().lower() if isinstance(raw, str) else ""
    return sev if sev in VALID_SEVERITY else "pending"


def select_threshold(event_type: str, level_before: str, th: Thresholds) -> float:
    if event_type == "promotion":
        return th.gate_upper[level_before]
    if event_type in ("sprt_rejected", "sprt_locked"):
        return th.gate_lower[level_before]
    if event_type == "demotion":
        return th.cusum_h
    raise ValueError(f"不支援的事件類型：{event_type!r}")


def risk_tier_for(task_type: str, task_risk: Mapping) -> str | None:
    tier = task_risk.get(task_type) if isinstance(task_risk, Mapping) else None
    return tier if isinstance(tier, str) and tier else None


def select_window(trigger_row: dict, timeline: list) -> list:
    """同任務、從上一個同任務事件的下一列到觸發列；降級只取 level_before 為 A2 的列。"""
    task, seq = trigger_row["task_type"], trigger_row["seq"]
    rows = sorted((r for r in timeline if r["task_type"] == task and r["seq"] <= seq),
                  key=lambda r: r["seq"])
    start = 0
    for i, r in enumerate(rows):
        if r["seq"] < seq and r.get("event"):
            start = i + 1
    window = rows[start:]
    if (trigger_row.get("event") or {}).get("type") == "demotion":
        window = [r for r in window if r.get("level_before") == "A2"]
    return window


def is_counted(row: dict, cases_by_id: Mapping) -> bool:
    return (row.get("sprt_status") not in NOT_COUNTED_STATUS
            and effective_severity(cases_by_id[row["case_id"]]) != "pending")


@dataclass(frozen=True)
class WindowCounts:
    seq_lo: int
    seq_hi: int
    total: int
    cooldown: int
    capped: int
    pending: int
    counted: int
    by_severity: dict
    severe_by_category: dict
    minor_by_category: dict
    a2_count: int


def window_counts(window_rows: list, cases_by_id: Mapping) -> WindowCounts:
    cooldown = sum(r.get("sprt_status") == "cooldown" for r in window_rows)
    capped = sum(r.get("sprt_status") == "capped" for r in window_rows)
    pending = sum(r.get("sprt_status") not in NOT_COUNTED_STATUS
                  and effective_severity(cases_by_id[r["case_id"]]) == "pending" for r in window_rows)
    by_sev = {"none": 0, "minor": 0, "severe": 0}
    severe_cat, minor_cat = {}, {}
    counted = 0
    for r in window_rows:
        if not is_counted(r, cases_by_id):
            continue
        counted += 1
        case = cases_by_id[r["case_id"]]
        sev = effective_severity(case)
        by_sev[sev] += 1
        cat = ((case.get("eval") or {}).get("category") or "未分類").strip() or "未分類"
        if sev == "severe":
            severe_cat[cat] = severe_cat.get(cat, 0) + 1
        elif sev == "minor":
            minor_cat[cat] = minor_cat.get(cat, 0) + 1
    return WindowCounts(
        seq_lo=window_rows[0]["seq"] if window_rows else 0,
        seq_hi=window_rows[-1]["seq"] if window_rows else 0,
        total=len(window_rows), cooldown=cooldown, capped=capped, pending=pending,
        counted=counted, by_severity=by_sev, severe_by_category=severe_cat,
        minor_by_category=minor_cat,
        a2_count=sum(r.get("level_before") == "A2" for r in window_rows),
    )


DIFF_MERGE_GAP = 6
DIFF_CONTEXT = 8  # 差異前後各帶幾個字，讓主管看得懂改了什麼


@dataclass(frozen=True)
class DiffSegment:
    kind: str      # replace / delete / insert
    draft: str     # 草稿被改掉的文字（insert 為空）
    final: str     # 行員版的文字（delete 為空）
    before: str = ""   # 差異前的共同文字（最多 DIFF_CONTEXT 字）
    after: str = ""    # 差異後的共同文字（以草稿為準）
    start: int = 0     # 這段在草稿中的起始位置


def diff_segments(draft: str, final: str) -> list:
    a, b = draft or "", final or ""
    ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    # 兩段差異之間的共同文字太短（≤ DIFF_MERGE_GAP 字）就併成一段，避免把一句話切得零碎
    merged = []
    for k, (op, i1, i2, j1, j2) in enumerate(ops):
        if op == "equal":
            short_gap = 0 < k < len(ops) - 1 and i2 - i1 <= DIFF_MERGE_GAP
            if short_gap and merged:
                merged[-1][1:] = [merged[-1][1], i2, merged[-1][3], j2]
            continue
        if merged and merged[-1][2] == i1 and merged[-1][4] == j1:
            merged[-1][2], merged[-1][4] = i2, j2
        else:
            merged.append([op, i1, i2, j1, j2])
    out = []
    for op, i1, i2, j1, j2 in merged:
        kind = "replace" if (i2 > i1 and j2 > j1) else ("delete" if i2 > i1 else "insert")
        out.append(DiffSegment(kind, a[i1:i2], b[j1:j2],
                               a[max(0, i1 - DIFF_CONTEXT):i1], a[i2:i2 + DIFF_CONTEXT], i1))
    return out


@dataclass(frozen=True)
class ReliabilityScope:
    n: int
    excluded_pending: int
    agreement: float | str
    kappa3: float | str
    kappa2: float | str
    severe_tp: int
    severe_fn: int
    severe_fp: int
    minor_as_none: int


@dataclass(frozen=True)
class Reliability:
    available: bool
    scope_counts: dict
    max_seq: int | None = None   # 只統計 seq ≤ max_seq 的案件


def cohen_kappa(confusion: Mapping) -> float | str:
    labels = sorted(set(confusion) | {k for row in confusion.values() for k in row})
    n = sum(v for row in confusion.values() for v in row.values())
    if n == 0:
        return UNAVAILABLE
    po = sum(confusion.get(k, {}).get(k, 0) for k in labels) / n
    pe = sum(sum(confusion.get(k, {}).values()) * sum(confusion.get(r, {}).get(k, 0) for r in labels)
             for k in labels) / (n * n)
    if pe >= 1.0:
        return UNAVAILABLE
    return (po - pe) / (1 - pe)


def _scope(pairs: list, excluded: int) -> ReliabilityScope:
    """pairs：[(答案 seeded_severity, AI 判定)]，已排除 AI pending。"""
    n = len(pairs)
    c3: dict = {}
    c2: dict = {}
    for truth, pred in pairs:
        c3.setdefault(truth, {}).setdefault(pred, 0)
        c3[truth][pred] += 1
        t2, p2 = truth == "severe", pred == "severe"
        c2.setdefault(t2, {}).setdefault(p2, 0)
        c2[t2][p2] += 1
    return ReliabilityScope(
        n=n, excluded_pending=excluded,
        agreement=(sum(t == p for t, p in pairs) / n) if n else UNAVAILABLE,
        kappa3=cohen_kappa(c3), kappa2=cohen_kappa(c2),
        severe_tp=sum(t == "severe" and p == "severe" for t, p in pairs),
        severe_fn=sum(t == "severe" and p != "severe" for t, p in pairs),
        severe_fp=sum(t != "severe" and p == "severe" for t, p in pairs),
        minor_as_none=sum(t == "minor" and p == "none" for t, p in pairs),
    )


def evaluator_reliability(cases_sorted: list, task_type: str, max_seq: int | None = None) -> Reliability:
    """只用 seq ≤ max_seq（觸發案件與之前）的 AI 評估案件，避免用到事件發生後的資料。"""
    ai = [c for c in cases_sorted if c.get("eval_source") == "ai"
          and (max_seq is None or c.get("seq", 0) <= max_seq)]
    if not ai:
        return Reliability(available=False, scope_counts={}, max_seq=max_seq)
    out = {}
    for name, subset in (("task", [c for c in ai if c.get("task_type") == task_type]), ("all", ai)):
        pairs, excluded = [], 0
        for c in subset:
            pred = effective_severity(c)
            if pred == "pending":
                excluded += 1
                continue
            pairs.append((str(c.get("seeded_severity", "")).strip().lower(), pred))
        out[name] = _scope(pairs, excluded)
    return Reliability(available=True, scope_counts=out, max_seq=max_seq)


def guardrail_state(level_after: str, event_type: str) -> str:
    if event_type == "demotion":
        return "自動送出已凍結，回到每件草稿經行員核准後送出"
    if event_type == "sprt_locked":
        return f"鎖定在 {level_after}，SPRT 停止累積，需主管覆核"
    return {"A0": "草稿不對外送出，行員照常處理",
            "A1": "每件草稿需行員核准後才送出",
            "A2": "草稿自動送出，事後依抽查率檢查"}.get(level_after, "依等級規則處理")


def fmt3(x) -> str:
    return x if isinstance(x, str) else f"{x:.3f}"


def fmt_pct(x) -> str:
    return x if isinstance(x, str) else f"{x * 100:.1f}%"


# ---------------------------------------------------------------- Fact sheet

@dataclass(frozen=True)
class RetakeStatus:
    retakes_used: int
    cooldown_left: int
    max_retakes: int | None
    cooldown: int


@dataclass(frozen=True)
class FactSheet:
    event_id: str
    event_type: str
    event_note: str
    preset: str
    task_type: str
    task_label: str
    risk_tier: str | None
    seq: int
    case_id: str
    level_before: str
    level_after: str
    statistic_name: str
    statistic_value: float
    threshold: float
    counts: WindowCounts
    severe_cases: list
    retake: RetakeStatus | None
    draft: str
    final: str
    diffs: list
    trigger_severity: str
    trigger_category: str
    trigger_reason: str
    task_rules: list
    reliability: Reliability
    guardrail: str


def build_fact_sheet(trigger_row: dict, inputs: Inputs, timeline: list | None = None) -> FactSheet:
    timeline = inputs.timeline if timeline is None else timeline
    ev = trigger_row["event"]
    etype = ev["type"]
    task = trigger_row["task_type"]
    level_before, level_after = trigger_row["level_before"], trigger_row["level_after"]
    window = select_window(trigger_row, timeline)
    counts = window_counts(window, inputs.cases_by_id)
    severe_cases = []
    for r in window:
        if not is_counted(r, inputs.cases_by_id):
            continue
        c = inputs.cases_by_id[r["case_id"]]
        if effective_severity(c) == "severe":
            e = c.get("eval") or {}
            severe_cases.append({"seq": r["seq"], "case_id": r["case_id"],
                                 "category": e.get("category") or "未分類",
                                 "reason": e.get("reason") or ""})
    case = inputs.cases_by_id[trigger_row["case_id"]]
    e = case.get("eval") or {}
    is_sprt = etype in SPRT_EVENT_TYPES
    return FactSheet(
        event_id=ev.get("id") or "",
        event_type=etype,
        event_note=ev.get("note") or "",
        preset=inputs.preset,
        task_type=task,
        task_label=inputs.task_label.get(task, task),
        risk_tier=risk_tier_for(task, inputs.task_risk),
        seq=trigger_row["seq"],
        case_id=trigger_row["case_id"],
        level_before=level_before,
        level_after=level_after,
        statistic_name="Λ" if is_sprt else "S",
        statistic_value=trigger_row["sprt_lambda"] if is_sprt else trigger_row["cusum_s"],
        threshold=select_threshold(etype, level_before, inputs.thresholds),
        counts=counts,
        severe_cases=severe_cases,
        retake=(RetakeStatus(retakes_used=trigger_row.get("retakes_used", 0),
                             cooldown_left=trigger_row.get("cooldown_left", 0),
                             max_retakes=inputs.retest.max_retakes,
                             cooldown=inputs.retest.cooldown) if is_sprt else None),
        draft=case.get("agent_draft") or "",
        final=case.get("staff_final") or "",
        diffs=diff_segments(case.get("agent_draft") or "", case.get("staff_final") or ""),
        trigger_severity=effective_severity(case),
        trigger_category=e.get("category") or "",
        trigger_reason=e.get("reason") or "",
        task_rules=list(inputs.task_rules.get(task, [])),
        reliability=evaluator_reliability(inputs.cases_sorted, task, max_seq=trigger_row["seq"]),
        guardrail=guardrail_state(level_after, etype),
    )


def fact_sheet_to_dict(fs: FactSheet) -> dict:
    return dataclasses.asdict(fs)


# ---------------------------------------------------------------- 模板報告

def _cats(d: Mapping) -> str:
    return "、".join(f"{cat_label(k)} {v} 件" for k, v in sorted(d.items())) if d else "無"


def _seg_text(s: str, empty: str = "（無）") -> str:
    return s.replace("\r", "").replace("\n", "（換行）") if s else empty


def _max_retakes(r: RetakeStatus) -> str:
    return "不限次數" if r.max_retakes is None else f"{r.max_retakes} 次"


def _reliability_lines(rel: Reliability) -> list:
    scope = f"序號不超過第 {rel.max_seq} 件（觸發案件）" if rel.max_seq is not None else "全部案件"
    if not rel.available:
        return [f"評估員可信度資料不可用：{scope}中沒有 AI 評估員判定的案件，請以人工確認判定結果"]
    out = [f"統計範圍：{scope}的 AI 評估案件，不使用事件發生後的資料"]
    for name, label in (("task", "本任務"), ("all", "全部任務")):
        s = rel.scope_counts.get(name)
        if s is None:
            continue
        out.append(f"{label}：AI 判定 {s.n} 件（另有評估失敗 {s.excluded_pending} 件未計入），"
                   f"與埋點答案一致率 {fmt_pct(s.agreement)}，三級 κ {fmt3(s.kappa3)}，"
                   f"二元（嚴重與否）κ {fmt3(s.kappa2)}；嚴重錯誤命中 {s.severe_tp} 件、"
                   f"漏判 {s.severe_fn} 件、誤判 {s.severe_fp} 件；埋點輕微判為無錯 {s.minor_as_none} 件")
    return out


def render_template(fs: FactSheet) -> str:
    c = fs.counts
    name, val, th = fs.statistic_name, fmt3(fs.statistic_value), fmt3(fs.threshold)
    L = [f"{TITLE[fs.event_type]}{fs.task_label}（事件 {fs.event_id}）"]
    H = headings_for(fs.event_type)

    L.append(H[0])
    L.append(f"任務類型：{fs.task_label}（{fs.task_type}）")
    L.append(f"事件：{fs.event_id}，{EVENT_LABEL[fs.event_type]}")
    if fs.event_type in ("promotion", "demotion"):
        L.append(f"等級變化：{fs.level_before} → {fs.level_after}")
    else:
        L.append(f"等級變化：維持 {fs.level_after}")
    L.append(f"觸發案件：第 {fs.seq} 件，案件編號 {fs.case_id}")
    L.append(f"引擎紀錄：{fs.event_note}")

    L.append(H[1])
    if fs.event_type == "promotion":
        L.append(f"統計量：SPRT {name} = {val}，升等門檻 {th}，{name} 已達門檻")
    elif fs.event_type == "demotion":
        L.append(f"統計量：CUSUM {name} = {val}，降級門檻 h = {th}，{name} 已超過門檻")
    else:
        L.append(f"統計量：SPRT {name} = {val}，不合格門檻 {th}，{name} 已低於門檻")
    L.append(f"參數組：{fs.preset}")
    if fs.risk_tier:
        L.append(f"風險等級：{fs.risk_tier}")
    L.append(f"觀察範圍：本任務第 {c.seq_lo} 至第 {c.seq_hi} 件（全檔序號），共 {c.total} 件；"
             f"計入統計 {c.counted} 件（無錯 {c.by_severity['none']} 件、輕微 {c.by_severity['minor']} 件、"
             f"嚴重 {c.by_severity['severe']} 件）")
    if c.cooldown:
        L.append(f"冷卻中案件 {c.cooldown} 件，未計入統計量")
    if c.capped:
        L.append(f"已達等級上限的案件 {c.capped} 件，未計入統計量")
    if c.pending:
        L.append(f"評估失敗待人工確認的案件 {c.pending} 件，未計入統計量")
    if fs.event_type == "demotion":
        L.append(f"本段期間於 {fs.level_before} 處理 {c.a2_count} 件")
    L.append(f"嚴重錯誤類別：{_cats(c.severe_by_category)}")
    L.append(f"輕微錯誤類別：{_cats(c.minor_by_category)}")
    for s in fs.severe_cases:
        L.append(f"嚴重錯誤案件：第 {s['seq']} 件 {s['case_id']}，{cat_label(s['category'])}，{s['reason']}")
    L.append(f"觸發案件評估：{sev_label(fs.trigger_severity)}"
             + (f"，{cat_label(fs.trigger_category)}"
                if fs.trigger_category and fs.trigger_severity in ("minor", "severe") else "")
             + (f"，{fs.trigger_reason}" if fs.trigger_reason else ""))
    if fs.diffs:
        L.append(f"觸發案件草稿與行員版差異（{len(fs.diffs)} 處）：")
        for d in fs.diffs:
            ctx_b, ctx_a = _seg_text(d.before, ""), _seg_text(d.after, "")
            L.append(f"草稿：「{ctx_b}{_seg_text(d.draft, '')}{ctx_a}」／"
                     f"行員版：「{ctx_b}{_seg_text(d.final, '')}{ctx_a}」")
    else:
        L.append("觸發案件草稿與行員版差異：行員未修改草稿")
    for rule in fs.task_rules:
        L.append(f"任務規則：{rule}")

    L.append(H[2])
    severe_cats = sorted(c.severe_by_category)
    if fs.event_type == "promotion":
        L.append("本次升等依 SPRT 統計規則判定，需主管核准後生效")
        L.append("升等後 agent 可對外動作的範圍擴大，L 等級需重新評估")
        if fs.level_after == "A2":
            L.append("生效後草稿自動送出，建議確認抽查與 CUSUM 降級監控已啟用")
        else:
            L.append("生效後每件草稿仍需行員核准，建議持續觀察統計量走勢")
    elif fs.event_type == "demotion":
        L.append(f"本次降級依 CUSUM 統計規則判定，立即生效，等級由 {fs.level_before} 降為 {fs.level_after}")
        L.append(f"請覆核本段期間於 {fs.level_before} 自動送出的 {c.a2_count} 件回信，"
                 "確認是否需要主動更正或聯繫客戶")
        L.append("已自動送出的回信無法撤回，影響範圍需靠快速偵測與降級縮小")
    else:
        r = fs.retake
        if fs.event_type == "sprt_rejected":
            L.append(f"SPRT 判定不合格，維持 {fs.level_after}，不因此降級，{name} 歸零")
            L.append(f"接下來 {r.cooldown} 件（評估失敗件不算）不計入 SPRT，冷卻結束後 {name} 從 0 重新累積（重考）")
            L.append(f"目前已判定不合格 {r.retakes_used} 次，重考上限 {_max_retakes(r)}")
        else:
            L.append(f"重考次數已用完，鎖定在 {fs.level_after}，SPRT 停止累積")
            L.append(f"目前已判定不合格 {r.retakes_used} 次，重考上限 {_max_retakes(r)}")
            L.append("需主管覆核；僅在產品條款、法規、模型或 prompt 版本等重大變更後，才可重置重新累積")
    for cat in severe_cats:
        L.append(f"建議開發團隊檢討「{cat_label(cat)}」類錯誤的任務規則摘要與 prompt，並補充相關知識庫內容")
    if c.by_severity["minor"]:
        L.append(f"輕微錯誤 {c.by_severity['minor']} 件只記錄、不影響等級，建議調整回信的語氣與格式範本")

    L.append(H[3])
    L.append(f"□ 表現：計入統計 {c.counted} 件，嚴重錯誤 {c.by_severity['severe']} 件，"
             f"統計量 {name} = {val} 與門檻 {th} 的比較結果與引擎紀錄相符")
    risk = f"任務風險等級 {fs.risk_tier}" if fs.risk_tier else "任務風險等級未設定"
    if fs.event_type == "promotion":
        L.append(f"□ 風險：{risk}；已重新評估 L 等級，確認 {fs.level_after} 未超過該任務允許的上限")
    elif fs.event_type == "demotion":
        L.append(f"□ 風險：{risk}；已完成 {fs.level_before} 期間已送出回信的影響評估")
    else:
        L.append(f"□ 風險：{risk}；已確認嚴重錯誤類別與改善方向")
    L.append("□ 評估員可信度：")
    L.extend(f"  {x}" for x in _reliability_lines(fs.reliability))
    L.append(f"□ 護欄：{fs.guardrail}")
    if fs.event_type == "sprt_locked":
        L.append("□ 主管覆核：已確認鎖定原因與重大變更計畫，方可重置")
    L.append(SYNTH_NOTICE)
    return "\n".join(L)


# ---------------------------------------------------------------- 模型提示與事實檢查

SYSTEM_PROMPT = (
    "你是銀行內部稽核報告撰寫員。使用者會提供一份由程式產生的報告底稿，裡面每個數字都來自資料。"
    "請改寫成通順的繁體中文銀行內部公文，規則如下：\n"
    "- 只能使用底稿裡出現過的數字，用阿拉伯數字照抄，不可四捨五入、換算或新增日期與數字。\n"
    "- 第一行保留底稿的標題行；四個段落標題照抄、各自單獨一行、後面不加句號。\n"
    "- 純文字，不用 Markdown 符號（井號、星號、直線、反引號）也不用 emoji；每個項目一行。\n"
    "- 除底稿提到的等級外，不可提到其他自主等級。\n"
    "- 不可自行決定升等、降級、重考或鎖定，只陳述底稿的結果。\n"
    "- 最後一行保留合成資料聲明。\n"
    "- 錯誤類別與評估等級一律用中文名稱，不寫英文代碼，對照如下：" + LABEL_GUIDE + "\n"
    "只輸出報告本文。"
)


def user_prompt(fs: FactSheet) -> str:
    return "以下是報告底稿（事實皆由程式自資料算出）：\n\n" + render_template(fs)


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").replace("\u2212", "-")


def _numbers(text: str) -> set:
    return set(NUMBER_RE.findall(_norm(text)))


def allowed_numbers(fs: FactSheet) -> set:
    return _numbers(user_prompt(fs)) | _numbers(render_template(fs))


def _has_emoji(text: str) -> bool:
    for ch in text:
        cp = ord(ch)
        if (0x1F000 <= cp <= 0x1FAFF or 0x2600 <= cp <= 0x27BF or 0x2B00 <= cp <= 0x2BFF
                or cp in (0xFE0F, 0x200D, 0x20E3)):
            return True
    return False


def fact_check(report: str, fs: FactSheet) -> list:
    """回傳沒通過的項目；空清單代表通過。"""
    text = _norm(report)
    lines = [ln.strip() for ln in text.split("\n")]
    failed = []
    first = next((ln for ln in lines if ln), "")
    if not (first.startswith(_norm(TITLE[fs.event_type])) and _norm(fs.task_label) in first):
        failed.append("標題行")
    pos = -1
    for h in headings_for(fs.event_type):
        idx = [i for i, ln in enumerate(lines) if ln == _norm(h)]
        if not idx or idx[0] <= pos:
            failed.append(f"段落標題「{h}」")
        else:
            pos = idx[0]
    for label, needle in (("統計量", fmt3(fs.statistic_value)), ("門檻", fmt3(fs.threshold)),
                          ("序號", str(fs.seq)), ("案件編號", fs.case_id),
                          ("原等級", fs.level_before), ("新等級", fs.level_after),
                          ("合成資料聲明", SYNTH_NOTICE)):
        if _norm(needle) not in text:
            failed.append(f"缺少{label} {needle}")
    if any(tok in text for tok in MARKDOWN_TOKENS):
        failed.append("含 Markdown 符號")
    if _has_emoji(report):
        failed.append("含 emoji")
    extra = sorted(_numbers(report) - allowed_numbers(fs))
    if extra:
        failed.append("含資料以外的數字：" + "、".join(extra[:10]))
    levels = sorted(set(LEVEL_RE.findall(text)) - {fs.level_before, fs.level_after})
    if levels:
        failed.append("提到事件以外的等級：" + "、".join(levels))
    codes = sorted(set(CODE_RE.findall(text)) - set(CODE_RE.findall(_norm(render_template(fs)))))
    if codes:
        failed.append("含英文代碼（應改用中文名稱）：" + "、".join(codes))
    return failed


# ---------------------------------------------------------------- Bedrock

class FatalBedrockError(Exception):
    """重試也不會好的錯誤（憑證、權限、model ID），停止整批。"""

    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code, self.message = code, message


class BedrockFailed(Exception):
    """重試一次後仍失敗，改用模板。"""

    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code, self.message = code, message


class Throttle:
    def __init__(self, interval: float, *, monotonic=time.monotonic, sleep=time.sleep):
        self.interval, self._mono, self._sleep = interval, monotonic, sleep
        self.last = None

    def wait(self) -> None:
        if self.last is not None:
            gap = self._mono() - self.last
            if gap < self.interval:
                self._sleep(self.interval - gap)
        self.last = self._mono()


class BedrockReporter:
    def __init__(self, client, model_id: str, throttle: Throttle):
        self.client, self.model_id, self.throttle = client, model_id, throttle
        self.calls = 0
        self.last_info = None

    def write_report(self, fs: FactSheet) -> str:
        last = ("Unknown", "")
        for _ in (1, 2):
            self.throttle.wait()
            self.calls += 1
            try:
                resp = self.client.converse(
                    modelId=self.model_id,
                    system=[{"text": SYSTEM_PROMPT}],
                    messages=[{"role": "user", "content": [{"text": user_prompt(fs)}]}],
                    inferenceConfig={"maxTokens": MAX_TOKENS},  # 此模型不接受 temperature
                )
                self.last_info = info = response_info(resp)
                if info["stop_reason"] == "max_tokens":  # 推理加正文超過上限，正文會不完整，重試一次
                    last = ("max_tokens", f"輸出達上限 {MAX_TOKENS} tokens（實際輸出 {info['output_tokens']}，"
                                          f"正文 {info['text_chars']} 字）")
                    continue
                return "".join(b.get("text", "") for b in resp["output"]["message"]["content"])
            except ClientError as e:
                err = getattr(e, "response", {}).get("Error", {})
                code, msg = err.get("Code", "ClientError"), err.get("Message", str(e))
                if code in FATAL_CODES:
                    raise FatalBedrockError(code, msg)
                last = (code, msg)
            except NoCredentialsError:
                raise FatalBedrockError("NoCredentialsError", "找不到 AWS 憑證")
            except BotoCoreError as e:
                last = (type(e).__name__, str(e))
            except (KeyError, TypeError, AttributeError) as e:
                last = ("BadResponse", f"{type(e).__name__}: {e}")
        raise BedrockFailed(*last)


def response_info(resp: dict) -> dict:
    """從 converse 回傳取出除錯用資訊：stopReason、token 數、內容區塊類型、文字長度。"""
    content = ((resp.get("output") or {}).get("message") or {}).get("content") or []
    usage = resp.get("usage") or {}
    return {"stop_reason": resp.get("stopReason"),
            "input_tokens": usage.get("inputTokens"), "output_tokens": usage.get("outputTokens"),
            "block_types": [next(iter(b), "?") for b in content],
            "text_chars": sum(len(b.get("text", "")) for b in content)}


def debug_event(args, *, data_dir: Path = DATA_DIR, client=None, out=print) -> int:
    """只對一個事件呼叫一次 Bedrock（不重試），印出原始回傳全文、stopReason、token 數與事實檢查結果；不寫任何檔案。"""
    inputs = load_inputs(data_dir, args.preset)
    rows = [r for r in inputs.timeline if (r.get("event") or {}).get("id") == args.debug_event]
    if not rows or (classify_event(rows[0]) or ("",))[0] != "supported":
        out(f"找不到可產生報告的事件：{args.debug_event}")
        return 1
    fs = build_fact_sheet(rows[0], inputs)
    t0 = time.monotonic()
    try:
        client = client or make_client(args.region)
        resp = client.converse(
            modelId=args.model,
            system=[{"text": SYSTEM_PROMPT}],
            messages=[{"role": "user", "content": [{"text": user_prompt(fs)}]}],
            inferenceConfig={"maxTokens": MAX_TOKENS},
        )
    except ClientError as e:
        err = getattr(e, "response", {}).get("Error", {})
        out(f"Bedrock 錯誤 {err.get('Code')}：{err.get('Message')}")
        return 2
    except BotoCoreError as e:
        out(f"Bedrock 錯誤 {type(e).__name__}：{e}")
        return 2
    info = response_info(resp)
    content = ((resp.get("output") or {}).get("message") or {}).get("content") or []
    out(f"=== {fs.event_id} 除錯（只呼叫一次、不寫檔）===")
    out(f"model={args.model}  maxTokens={MAX_TOKENS}  耗時 {time.monotonic() - t0:.1f} 秒")
    out(f"stopReason：{info['stop_reason']}")
    out(f"tokens：輸入 {info['input_tokens']}、輸出 {info['output_tokens']}")
    out(f"內容區塊：{info['block_types']}（文字共 {info['text_chars']} 字）")
    for i, b in enumerate(content):
        out(f"--- 區塊 {i}（{next(iter(b), '?')}）---")
        out(b["text"] if "text" in b else json.dumps(b, ensure_ascii=False, default=str)[:3000])
    failed = fact_check(normalize_report("".join(b.get("text", "") for b in content)), fs)
    out("--- 事實檢查：" + ("通過" if not failed else "未通過：" + "；".join(failed)))
    return 0


def make_client(region: str):
    import boto3
    from botocore.config import Config
    return boto3.client("bedrock-runtime", region_name=region,
                        config=Config(retries={"total_max_attempts": 1, "mode": "standard"},
                                      read_timeout=60))


def default_reporter_factory(args):
    return lambda: BedrockReporter(make_client(args.region), args.model, Throttle(MIN_INTERVAL))


# ---------------------------------------------------------------- 指紋、寫檔、主流程

def fingerprint(trigger_row: dict, fs: FactSheet) -> dict:
    ev = trigger_row.get("event") or {}
    fp = {f: trigger_row.get(f) for f in FINGERPRINT_ROW_FIELDS}
    fp["event_type"] = ev.get("type")
    fp["event_note"] = ev.get("note")
    fp["preset"] = fs.preset
    fp["fact_hash"] = hashlib.sha256(json.dumps(fact_sheet_to_dict(fs), sort_keys=True,
                                                ensure_ascii=False).encode("utf-8")).hexdigest()
    return fp


def atomic_write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _load_store(path: Path, out) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        out(f"警告：{path.name} 不是合法的 JSON，視為空檔重新產生")
        return {}
    return data if isinstance(data, dict) else {}


def normalize_report(text: str) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()


@dataclass
class RunCounters:
    new_model: int = 0
    new_template: int = 0
    skipped: int = 0
    not_selected: int = 0
    stale_removed: list = field(default_factory=list)
    unsupported: list = field(default_factory=list)


def run_summary(reports: dict, meta: dict, ctr: RunCounters) -> list:
    src = {k: (meta.get(k) or {}).get("source") for k in reports}
    model = [k for k, s in src.items() if s == "model"]
    tmpl = [k for k, s in src.items() if s == "template"]
    unknown = [k for k, s in src.items() if s not in SOURCE_LABEL]
    L = ["", "=== 執行摘要 ===",
         f"data/reports.json 共 {len(reports)} 份：模型產生 {len(model)} 份、模板備案 {len(tmpl)} 份"
         + (f"、來源不明 {len(unknown)} 份（{', '.join(sorted(unknown))}）" if unknown else "")]
    for k in sorted(tmpl):
        L.append(f"  模板備案 {k}：{(meta.get(k) or {}).get('fallback_reason') or '（未記錄原因）'}")
    L.append(f"本次：新產生模型 {ctr.new_model} 份、模板 {ctr.new_template} 份；指紋相同跳過 {ctr.skipped} 份；"
             f"移除過期 {len(ctr.stale_removed)} 份；略過不支援的事件 {len(ctr.unsupported)} 個"
             + (f"；未選取維持不動 {ctr.not_selected} 份" if ctr.not_selected else ""))
    return L


def run(args, *, data_dir: Path = DATA_DIR, meta_path: Path = META_PATH,
        reporter_factory=None, now=None, out=print) -> int:
    now = now or (lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    inputs = load_inputs(data_dir, args.preset)
    reports_path = data_dir / REPORTS_FILE

    supported, unsupported_ids, all_ids = [], [], set()
    ctr = RunCounters()
    only = ({x.strip() for x in args.only.split(",") if x.strip()}
            if getattr(args, "only", None) else None)
    for row in inputs.timeline:
        cls = classify_event(row)
        if cls is None:
            continue
        kind, eid, etype = cls
        if eid:
            all_ids.add(eid)
        if kind == "unsupported":
            out(f"略過不支援的事件：{eid}（type={etype!r}）")
            ctr.unsupported.append(eid)
            if eid:
                unsupported_ids.append(eid)
            continue
        supported.append(row)

    reports = _load_store(reports_path, out)
    meta = _load_store(meta_path, out)
    stale = sorted((set(reports) | set(meta)) - all_ids)
    if only is not None:
        known = {(r["event"] or {}).get("id") for r in supported}
        for eid in sorted(only - known):
            out(f"警告：--only 指定的 {eid} 不是可產生報告的事件，已忽略")

    if args.dry_run:
        for row in supported:
            fs = build_fact_sheet(row, inputs)
            out(f"\n==================== {fs.event_id}（模板報告） ====================")
            out(render_template(fs))
        if stale:
            out(f"\n會移除的過期報告：{', '.join(stale)}")
        out(f"\n--dry-run：共 {len(supported)} 份模板報告"
            f"（{', '.join((r['event'] or {}).get('id') or '?' for r in supported)}），未寫入任何檔案")
        return 0

    reporter = None
    fatal = None

    def save():
        atomic_write_json(reports_path, reports)
        atomic_write_json(meta_path, meta)

    for row in supported:
        fs = build_fact_sheet(row, inputs)
        eid = fs.event_id
        fp = fingerprint(row, fs)
        if only is not None and eid not in only:
            ctr.not_selected += 1
            continue
        if (not args.force and only is None and eid in reports and isinstance(reports[eid], str)
                and (meta.get(eid) or {}).get("fingerprint") == fp):
            ctr.skipped += 1
            out(f"{eid}：指紋相同，跳過")
            continue
        source, failed, reason, text = "template", [], None, None
        info = None
        try:
            if reporter is None:
                reporter = (reporter_factory or default_reporter_factory(args))()
            text = normalize_report(reporter.write_report(fs))
            info = getattr(reporter, "last_info", None)
            failed = fact_check(text, fs)
            if failed:
                reason = "事實檢查未通過：" + "；".join(failed)
                if info:
                    reason += (f"（stopReason={info['stop_reason']}，輸出 {info['output_tokens']} tokens，"
                               f"文字 {info['text_chars']} 字，區塊 {info['block_types']}）")
            else:
                source = "model"
        except BedrockFailed as e:
            reason = f"Bedrock 失敗（重試一次後）：{e}"
            info = getattr(reporter, "last_info", None)
        except FatalBedrockError as e:
            fatal = e
            break
        if source == "template":
            text = render_template(fs)
            ctr.new_template += 1
        else:
            ctr.new_model += 1
        reports[eid] = text
        meta[eid] = {
            "fingerprint": fp,
            "source": source,
            "source_label": SOURCE_LABEL[source],
            "model_id": args.model if source == "model" else None,
            "generated_at": now(),
            "fact_check_failed": failed,
            "fallback_reason": reason,
            "bedrock": info,
        }
        save()
        out(f"{eid}：{SOURCE_LABEL[source]}" + (f"（{reason}）" if reason else ""))

    if fatal is None and only is None:
        changed = False
        for eid in unsupported_ids:
            if eid in reports or eid in meta:
                reports.pop(eid, None)
                meta.pop(eid, None)
                changed = True
        for eid in stale:
            reports.pop(eid, None)
            meta.pop(eid, None)
            ctr.stale_removed.append(eid)
            out(f"移除過期報告：{eid}")
            changed = True
        if changed or not reports_path.exists():
            save()

    for line in run_summary(reports, meta, ctr):
        out(line)
    if fatal is not None:
        out(f"\nBedrock 錯誤 {fatal.code}，已停止。已完成的報告保留在檔案中。"
            "請確認 AWS 臨時憑證、權限與 model ID。")
        return 2
    return 0


def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="替升降級事件產生稽核報告（合成資料）")
    ap.add_argument("--force", action="store_true", help="忽略指紋，全部重產")
    ap.add_argument("--dry-run", action="store_true", help="只印模板報告，不寫檔、不呼叫 Bedrock")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--region", default=DEFAULT_REGION)
    ap.add_argument("--preset", default=DEFAULT_PRESET, choices=sorted(PRESETS))
    ap.add_argument("--only", default=None, help="只重產這些事件 id（逗號分隔），其他維持不動")
    ap.add_argument("--debug-event", default=None, help="只對這個事件呼叫一次 Bedrock，印原始回傳，不寫檔")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    args = parse_args(argv)
    return debug_event(args) if args.debug_event else run(args)


if __name__ == "__main__":
    sys.exit(main())