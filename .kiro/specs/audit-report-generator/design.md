# Design Document

## Overview

The Audit Report Generator (`reports/generate_reports.py`) is the 線 A batch tool that turns each
level-related event in `data/timeline.json` into a Traditional-Chinese audit memo and writes the
memos to `data/reports.json`, keyed by `event.id` as `docs/contract.md` §3 requires. Four event types
get a memo: `promotion` (【升等報告】), `demotion` (【降級報告】), `sprt_rejected` (【判定不合格報告】),
and `sprt_locked` (【鎖定報告】). Any other event type (for example `reset`) is skipped and printed,
never raised. Every number in a memo is computed deterministically in Python from the timeline, the
cases, and the engine configuration of the chosen preset. Amazon Bedrock (model
`us.anthropic.claude-sonnet-5`) only writes prose around those fixed facts; it never decides a level.
When the model output fails a deterministic fact check, or Bedrock fails after one retry, the tool
stores a deterministic template memo built from the same facts and records in a sidecar which reports
are 「模型產生」 and which are 「模板備案」, with the fallback reason.

The design keeps a hard seam between **pure fact computation** (no I/O, fully unit-testable offline)
and **effectful orchestration** (file reads/writes, Bedrock calls). The Bedrock client and the
clock/sleep are injected so the test suite runs with no credentials and no network, with a mocked
clock for throttle timing.

### Inputs and engine coupling

The only data inputs are `data/timeline.json` and `data/cases.json` (Requirement 2.1, 2.2). The
generator never opens `data/demo_reset_timeline.json`: the path is not defined anywhere in the
module, and the loader does not glob or list `data/`. The merged AI result already lives in each
case's `eval` field (merged by `engine/merge_eval.py`), alongside `seeded_severity` (the answer key),
`eval_source` (`ai` or `seeded`), and optional `eval_model`; there is no separate
`data/eval_results.json` input.

Thresholds, the retest policy, and the risk tier come from `engine.config`:

- `Engine_Config = engine.config.PRESETS[preset]`, with `preset` defaulting to
  `engine.config.DEFAULT_PRESET`.
- SPRT thresholds per `level_before` from `Engine_Config.gate_for(level_before)`: `.upper` and
  `.lower`; CUSUM threshold from `Engine_Config.cusum.h`.
- Retest policy from `Engine_Config.retest`, read defensively with `getattr(retest, "cooldown", 50)`
  and `getattr(retest, "max_retakes", 2)` so the tool still runs if a future `RetestPolicy` drops a
  field. The current policy is `cooldown = 50`, `max_retakes = 2`. `max_retakes = None` (unlimited,
  kept in `engine/config.py` for simulation only) is rendered as 「不限次數」.
- Risk tier from `getattr(engine.config, "TASK_RISK", None)`; when the attribute is missing, is not a
  mapping, or has no entry for the task type, the Event has no Risk_Tier (Requirement 2.9). The main
  line maps both `inquiry` and `dispute` to `L2`.

The generator never re-runs the SPRT or CUSUM update. It reads Λ (`sprt_lambda`), S (`cusum_s`), the
level fields, `sprt_status`, `cooldown_left`, `retakes_used`, and `event.note` straight from the
Trigger_Row (Requirement 2.4).

### Engine row semantics the generator relies on

From `engine/run.py` `process()` (read only, not modified):

- `sprt_status` is one of `observing`, `promoted`, `rejected`, `locked`, `capped`, `cooldown`. A row
  whose case is `pending` keeps `observing` and leaves Λ and S unchanged.
- `cooldown` rows (after a rejection) and `capped` rows (level already at `cap_for(task)`) do not move
  Λ. Both are excluded from the Counted_Window and counted separately (Cooldown_Rows, Capped_Rows).
- At A2 the engine runs only CUSUM; a `demotion` resets Λ, S, and the cooldown.
- Every event carries `prev_hash` and `hash` added by `engine.audit_chain.chain`. These are the
  Hash_Fields and never reach the Fact_Sheet, the model prompt, the template, or the Fingerprint.

### Design principles

- Deterministic numbers in code, prose from the LLM, mirroring the product rule that 升降級 and fact
  numbers are program-decided and the LLM only produces 白話文字.
- Reuse the proven Bedrock pattern from `evaluator/evaluate.py` (`Throttle`,
  `Config(retries total_max_attempts=1)`, `FATAL_CODES`, `converse` with only `maxTokens` in
  `inferenceConfig`) rather than inventing a new one.
- Only touch 線 A files. Read fixed facts from 線 B and shared modules by import; do not modify them.
- Explicit allowlists: the Fact_Sheet and the Fingerprint are built by naming each field read from
  the Trigger_Row. No code path copies the `event` dict or iterates over row keys, so the Hash_Fields
  cannot leak in.
- Unknown input never crashes the run: an Unsupported_Event is skipped with a printed line.
- Incremental and idempotent: fingerprints let reruns skip unchanged events and replace stale ones,
  so Bedrock calls (rate-limited to ≤1/sec) are spent only where the timeline facts, the preset, or an
  engine rule changed. A hash-chain update alone costs no Bedrock call.

### Language and runtime

Python 3.13, standard library plus `boto3`/`botocore` only. Code and comments follow the existing
repository style (Traditional Chinese docstrings/comments).

### Cross-package reads (line independence)

`reports/` imports fixed facts from other packages, run from the repository root:

- `engine.config` → `PRESETS`, `DEFAULT_PRESET`, `LEVELS`, and through them the SPRT gates, CUSUM `h`,
  and the `retest` policy; `TASK_RISK` through `getattr`. `SPRTParams.llr` / `CUSUMParams.llr` are used
  by the tests only (see Testing Strategy).
- `engine.run` → `TASK_LABEL` (`{"inquiry": "一般詢問", "dispute": "爭議處理"}`) and
  `normalize_severity` semantics (reimplemented as a small local helper so the generator owns its
  Effective_Severity rule and does not depend on an engine function that also prints warnings).
  The tests also call `engine.run.process` to build Synthetic_Fixtures.
- `evaluator.generate_data` → `TASK_RULES`. `evaluator/` has no `__init__.py`; `evaluator/evaluate.py`
  reaches `generate_data` through a `sys.path` insert. To import `evaluator.generate_data` as a
  submodule cleanly, the tool adds the repository root to `sys.path` only if needed and imports it;
  if that import fails, it falls back to loading the module by file path with `importlib.util`.
  `evaluator/` belongs to 線 A, but the only `evaluator/` change in scope is the two-line edit to
  `evaluate.py` (Requirement 13), so the design adds no `evaluator/__init__.py`.

**Cohen's kappa: reimplement in `reports/`, do not import `analysis/evaluator_audit.py`.**
`analysis/` is not one of 線 A's folders in `.kiro/steering/product.md` §9. Reimplementing the small,
self-contained kappa/agreement math (about 20 lines) keeps 線 A free of a cross-line runtime
dependency and lets the generator define its own result shape and the "無法計算" rule
(Requirement 4.9). A model-based property test checks it against the standard definition.

## Delivery Order

Feature freeze is 12/4 21:00. The order mirrors the Delivery priority in `requirements.md`; every
requirement stays in scope.

**Core path (deliver first).** Each step leaves a runnable tool.

1. Load: `parse_args`, `load_inputs` (timeline and cases only, loader errors, preset, thresholds,
   retest view, labels, rules, risk tier). Requirements 1, 2.
2. Facts: `classify_event` (supported vs unsupported, skip and print), `select_window`,
   `window_counts`, `diff_segments`, `evaluator_reliability`, `guardrail_state`, `build_fact_sheet`
   with no Hash_Fields. Requirements 3.1–3.4, 4.
3. Template: `render_template` and `fact_check`; every Template_Report passes. Requirements 5, 7.1–7.4,
   7.9.
4. Write `data/reports.json` and `reports/reports_meta.json` with `atomic_write_json` after each
   event, with Report_Source and Fallback_Reason in the Meta_File; remove stored entries keyed by
   Unsupported_Event ids. Requirements 3.5, 7.5–7.8, 8.6, 8.7.
5. `--dry-run`: Fact_Sheet and Template_Report for every supported Event, print, write nothing, no
   client. Requirement 6.9.
6. Bedrock: `Throttle`, `BedrockReporter`, retry once, Fatal_Error stop, fact check then template
   fallback. Requirements 6, 7.5–7.7.

Until step 7 lands, every non-dry run regenerates all supported Events (the behavior of `--force`)
and prints a one-line count of model and template reports.

**Later (after the core path works).**

7. `fingerprint` from the allowlist, skip rule, `--force`, stale-id removal, hash-only change skipped.
   Requirements 8.1–8.5, 8.8, 8.9.
8. Full Run_Summary: totals over all stored reports, template list with reasons, unknown-source ids,
   this-run counters including skipped Unsupported_Events. Requirement 10.

**Side tasks (independent, any time before the freeze).** `requirements.txt` (Requirement 11),
Steering_File (Requirement 12), `evaluator/evaluate.py` (Requirement 13). See Component 9.

Test_Suite criteria (Requirement 9) are delivered with the step they cover.

## Architecture

```
python -m reports.generate_reports [--force] [--dry-run] [--model ID] [--region R] [--preset NAME]
        │
        ▼
   main(argv)                     ── CLI parse, defaults, --preset validation, console UTF-8 setup
        │
        ▼
   Orchestrator (effectful)
   ├─ load_inputs(preset)         ── data/timeline.json + data/cases.json only;
   │                                 thresholds/retest/labels/rules/risk tier from engine.config
   ├─ for each Event row in timeline order:
   │     classify_event()         ── PURE: supported → continue; unsupported → print id + type, skip
   │     build_fact_sheet()       ── PURE: allowlisted row fields, window, counts, diff,
   │                                 reliability, guardrail, risk tier; no Hash_Fields
   │     fingerprint()            ── PURE: allowlisted fields + preset + fact_hash
   │     skip? (meta + reports)   ── incremental decision (later step)
   │     generate_report():
   │        ├─ dry-run → Template_Report (no client)
   │        ├─ model → BedrockReporter.converse → normalize newlines → fact_check()
   │        │        fail/err → Template_Report
   │        └─ Template_Report
   │     atomic_write reports.json + meta.json   ── after each stored event
   ├─ remove entries keyed by Unsupported_Event ids (reported as unsupported)
   ├─ remove stale ids (absent from timeline events)
   └─ print Run_Summary

   Pure core (no I/O, no Bedrock):
     classify_event, effective_severity, select_window, window_counts, diff_segments,
     evaluator_reliability, cohen_kappa, guardrail_state, select_threshold, risk_tier_for,
     build_fact_sheet, user_prompt, render_template, fact_check, fingerprint, fmt3 / fmt_pct
```

### Module layout

```
reports/
  __init__.py                 # marks the package (Requirement 1.1)
  generate_reports.py         # everything below (single module, like evaluator/evaluate.py)
  test_generate_reports.py    # unittest, offline
  reports_meta.json           # generated sidecar (Meta_File)
```

Keeping the implementation in one module matches the repository convention (`evaluator/evaluate.py`,
`engine/run.py` are each a single file) and keeps the pure functions importable by the test module.

## Components and Interfaces

### 1. CLI and defaults

```python
DEFAULT_MODEL  = "us.anthropic.claude-sonnet-5"
DEFAULT_REGION = "us-west-2"
MIN_INTERVAL   = 1.05          # seconds between Bedrock requests, incl. retries
MAX_TOKENS     = 4000          # only inferenceConfig key sent; reasoning tokens count toward it (Requirement 14.1)

def parse_args(argv=None) -> argparse.Namespace:
    # --force, --dry-run (store_true); --model (default DEFAULT_MODEL); --region (default DEFAULT_REGION)
    # --only (comma-separated event ids), --debug-event (one event id); see Component 11
    # --preset (choices = sorted(engine.config.PRESETS), default engine.config.DEFAULT_PRESET)
```

`--preset` accepts only names in `engine.config.PRESETS`; argparse `choices` rejects an unknown name
(Requirement 1.6). `main()` sets the Windows/PowerShell console to UTF-8 before printing Chinese: it
calls `sys.stdout.reconfigure(encoding="utf-8")` / `sys.stderr.reconfigure(encoding="utf-8")` when
available, and the module docstring documents `$env:PYTHONIOENCODING = "utf-8"` as the fallback.

### 2. Input loading

```python
TIMELINE_FILE = "timeline.json"     # the only Timeline source (Requirement 2.2)
CASES_FILE    = "cases.json"

@dataclass(frozen=True)
class Inputs:
    timeline: list[dict]
    cases_by_id: dict[str, dict]
    cases_sorted: list[dict]          # by seq
    preset: str
    thresholds: "Thresholds"          # from PRESETS[preset]
    retest: "RetestView"              # cooldown, max_retakes read via getattr
    task_label: dict[str, str]        # engine.run.TASK_LABEL
    task_rules: dict[str, list[str]]  # evaluator.generate_data.TASK_RULES
    task_risk: dict[str, str]         # from getattr(engine.config, "TASK_RISK", None); {} when absent

def load_inputs(data_dir: Path, preset: str) -> Inputs: ...
```

- `load_inputs` opens exactly `data_dir / TIMELINE_FILE` and `data_dir / CASES_FILE`. No other path
  under `data_dir` is opened, so `data/demo_reset_timeline.json` stays unread (Requirement 2.2).
- A missing file or invalid JSON raises `SystemExit` with a non-zero status naming the file, before
  any output file is written (Requirement 2.5).
- Every Timeline row's `case_id` is checked against `cases_by_id`; an unmatched id raises `SystemExit`
  naming the case id and, for a Trigger_Row, the Event id, before any Bedrock client is created
  (Requirement 2.6).
- AI judgements come from each case's `eval` field; the answer key is each case's `seeded_severity`.
- `task_risk` is built as
  `raw = getattr(engine.config, "TASK_RISK", None); task_risk = dict(raw) if isinstance(raw, Mapping) else {}`
  (Requirement 2.9).

```python
@dataclass(frozen=True)
class Thresholds:
    gate_upper: dict[str, float]   # {"A0": .., "A1": ..}  SPRT upper per level_before
    gate_lower: dict[str, float]   # {"A0": .., "A1": ..}  SPRT lower per level_before
    cusum_h: float

@dataclass(frozen=True)
class RetestView:
    cooldown: int                  # getattr(retest, "cooldown", 50)
    max_retakes: int | None        # getattr(retest, "max_retakes", 2)
```

`Thresholds` is built once from `PRESETS[preset]` by reading `gate_for(level).upper/.lower` for each
level in `engine.config.LEVELS` below A2 and `cusum.h` (Requirement 2.3).

### 3. Pure fact computation

All functions below are pure (no I/O, no global state) and live at module top level so the test
module imports them directly.

```python
SUPPORTED_EVENT_TYPES = ("promotion", "demotion", "sprt_rejected", "sprt_locked")
SPRT_EVENT_TYPES      = ("promotion", "sprt_rejected", "sprt_locked")
VALID_SEVERITY        = ("none", "minor", "severe", "pending")
NOT_COUNTED_STATUS    = ("cooldown", "capped")

def classify_event(row: dict) -> tuple[str, str | None, object] | None:
    """Return None when row["event"] is null. Otherwise return (kind, event_id, event_type) with
    kind "supported" when event.get("type") is a str in SUPPORTED_EVENT_TYPES, else "unsupported".
    Uses .get() only, so a missing, null, or non-string type is "unsupported" and never raises."""
```

The orchestrator prints one line per Unsupported_Event, for example
`略過不支援的事件：<id>（type=<type>）`, and moves on (Requirement 3.3). No lookup keyed by event
type (`TITLE`, `select_threshold`, section-三 text) is reached for an unsupported type, so the run
finishes with the same exit status as a run without Unsupported_Events (Requirement 3.4).

```python
def effective_severity(case: dict) -> str:
    """eval.severity trimmed and lower-cased; any value outside VALID_SEVERITY -> 'pending'.
    Matches engine.run.normalize_severity without the warning print."""

def select_threshold(event_type: str, level_before: str, th: Thresholds) -> float:
    # promotion                      -> th.gate_upper[level_before]
    # sprt_rejected / sprt_locked    -> th.gate_lower[level_before]
    # demotion                       -> th.cusum_h

def risk_tier_for(task_type: str, task_risk: dict[str, str]) -> str | None:
    # task_risk.get(task_type), or None
```

The lock/reject threshold is the SPRT lower bound of the gate for `level_before`; `sprt_locked` and
`sprt_rejected` share that selection (Requirement 4.2).

#### Window derivation from timeline rows

The Window is derived from the Timeline, not by re-running the engine (Requirement 4.3).

```python
def select_window(trigger_row: dict, timeline: list[dict]) -> list[dict]:
    """Rows of the Event's task_type, in seq order, from the row after the Prior_Event_Row
    (the latest same-task row with event != null and seq < trigger seq, of any event type)
    up to and including the Trigger_Row. When there is no Prior_Event_Row, start at the first row of
    that task_type. For a demotion Event, keep only rows whose level_before == 'A2'."""
```

- **Cooldown_Rows**: Window rows whose `sprt_status == "cooldown"`.
- **Capped_Rows**: Window rows whose `sprt_status == "capped"`.
- **Pending_Rows**: Window rows whose case Effective_Severity is `pending`.
- **Counted_Window**: Window rows whose `sprt_status` is not in `NOT_COUNTED_STATUS` and whose case
  Effective_Severity is not `pending`. For SPRT_Events these are the cases that moved Λ; for a
  `demotion` Event these are the cases that moved S.

A row is classified as cooldown or capped by its status first; a pending case on such a row is not
possible because the engine only sets `cooldown`/`capped` for non-pending cases. The three
not-counted groups are therefore disjoint, and
`counted + cooldown + capped + pending == total`.

Walking back to the previous same-task event gives the right lower bound: after a `promotion`,
`sprt_rejected`, or `sprt_locked` the SPRT accumulation restarts, and a `demotion` ends the A2 period.

```python
@dataclass(frozen=True)
class WindowCounts:
    seq_lo: int                          # first Window seq (trigger seq when single-row)
    seq_hi: int                          # trigger seq
    total: int                           # Window rows
    cooldown: int                        # Cooldown_Rows
    capped: int                          # Capped_Rows
    pending: int                         # Pending_Rows
    counted: int                         # Counted_Window rows
    by_severity: dict[str, int]          # none, minor, severe over Counted_Window
    severe_by_category: dict[str, int]   # over Counted_Window
    minor_by_category: dict[str, int]    # over Counted_Window
    a2_count: int                        # Window rows with level_before == "A2" (demotion)

def window_counts(window_rows, cases_by_id) -> WindowCounts: ...
```

Per-severity and per-category counts are taken over the Counted_Window only (Requirement 4.4). For a
`demotion` Event, `a2_count` is the number of Window rows processed at A2 (Requirement 4.5), and the
severe listing (seq, case id, `eval.category`, `eval.reason`) is drawn from the Counted_Window severe
rows.

```python
@dataclass(frozen=True)
class DiffSegment:
    kind: str      # "replace" | "delete" | "insert"
    draft: str     # substring removed/changed from agent_draft ("" for insert)
    final: str     # substring in staff_final ("" for delete)

def diff_segments(draft: str, final: str) -> list[DiffSegment]:
    """char-level difflib.SequenceMatcher(None, draft, final, autojunk=False);
    keep only non-'equal' opcodes. Rendered later as 「草稿：…／行員版：…」."""
```

Concatenating, in order, each `equal` run plus the `final` side of every segment reconstructs
`staff_final` exactly (Requirement 4.7, Property 9).

#### Evaluator reliability (AI vs answer key)

```python
@dataclass(frozen=True)
class ReliabilityScope:
    n: int                 # pairs counted (pending AI results excluded)
    excluded_pending: int
    agreement: float
    kappa3: float | str    # three-class none/minor/severe, or "無法計算"
    kappa2: float | str    # severe vs non-severe, or "無法計算"
    severe_tp: int
    severe_fn: int
    severe_fp: int
    minor_as_none: int     # seeded minor judged none

@dataclass(frozen=True)
class Reliability:
    available: bool
    scope_counts: dict[str, ReliabilityScope]  # {"task": .., "all": ..}

def evaluator_reliability(cases_sorted, task_type, max_seq=None) -> Reliability: ...
# build_fact_sheet passes max_seq = Trigger_Row seq; Reliability also stores max_seq (Requirement 4.8)
```

Reliability is computed over the AI_Evaluated_Cases only, the cases whose `eval_source == "ai"`. A case
with no `eval_source` field is outside that set (Requirement 2.8). For each such case it compares
`effective_severity(case)` (the AI judgement) against `case["seeded_severity"]` (the answer key),
building one `ReliabilityScope` restricted to `task_type` and one over all AI_Evaluated_Cases. AI
results that are `pending` are excluded from agreement and both kappas and counted in
`excluded_pending` (Requirement 4.8). When there are no AI_Evaluated_Cases at all,
`available = False` and each Report states that reliability data is unavailable (Requirement 2.7).

```python
def cohen_kappa(confusion: dict[str, dict[str, int]]) -> float | str:
    """κ = (po - pe)/(1 - pe). When pe == 1 κ is undefined -> return "無法計算" (Requirement 4.9)."""

def guardrail_state(level_after: str, event_type: str) -> str:
    # demotion              -> 凍結自動送出、每件人工覆核（A2 送出的無法撤回，靠快速偵測縮小影響）
    # sprt_locked           -> 鎖定在 level_after、SPRT 停止累積、需主管覆核
    # level_after == "A0"   -> 草稿不送出
    # level_after == "A1"   -> 每件需行員核准後送出
    # level_after == "A2"   -> 自動送出、事後抽查

def fmt3(x: float) -> str:        # f"{x:.3f}"        (statistic, threshold, kappa)
def fmt_pct(x: float) -> str:     # f"{x*100:.1f}%"   (rates)
```

(Requirements 4.10, 4.11.) A kappa stored as the string `"無法計算"` is passed through unchanged.

### 4. Fact_Sheet

```python
@dataclass(frozen=True)
class FactSheet:
    event_id: str
    event_type: str            # one of SUPPORTED_EVENT_TYPES
    event_note: str            # Trigger_Row event.note
    preset: str
    task_type: str
    task_label: str
    risk_tier: str | None      # engine.config.TASK_RISK[task_type] or None (Requirement 4.12)
    seq: int
    case_id: str
    level_before: str
    level_after: str
    statistic_name: str        # "Λ" for SPRT_Events, "S" for demotion
    statistic_value: float     # sprt_lambda or cusum_s from the Trigger_Row (Requirement 2.4)
    threshold: float
    counts: WindowCounts
    severe_cases: list[dict]   # [{seq, case_id, category, reason}] over the Counted_Window
    retake: "RetakeStatus | None"   # SPRT_Events only (Requirement 4.6)
    draft: str
    final: str
    diffs: list[DiffSegment]
    trigger_severity: str
    trigger_category: str
    trigger_reason: str
    task_rules: list[str]
    reliability: Reliability
    guardrail: str

@dataclass(frozen=True)
class RetakeStatus:
    retakes_used: int          # Trigger_Row retakes_used
    cooldown_left: int         # Trigger_Row cooldown_left
    max_retakes: int | None    # from RetestView
    cooldown: int              # from RetestView

def build_fact_sheet(trigger_row, inputs, timeline) -> FactSheet: ...

def fact_sheet_to_dict(fs: FactSheet) -> dict:
    """dataclasses.asdict(fs): JSON-serializable, no hash / prev_hash keys.
    Used by user_prompt and by the Fingerprint fact_hash."""
```

`build_fact_sheet` reads from the Trigger_Row only these names: `seq`, `case_id`, `task_type`,
`level_before`, `level_after`, `sprt_lambda`, `cusum_s`, `sprt_status`, `cooldown_left`,
`retakes_used`, `event["id"]`, `event["type"]`, `event["note"]`. It never stores the `event` dict or
the row itself. `FactSheet` has no field for `hash` or `prev_hash`, and `user_prompt(fs)` and
`render_template(fs)` take only the `FactSheet`, so the Hash_Fields reach neither the model nor the
template (Requirement 4.13).

`statistic_name`/`statistic_value`: Λ (`sprt_lambda`) for `promotion`, `sprt_rejected`, and
`sprt_locked`; S (`cusum_s`) for `demotion`. `RetakeStatus` is attached for SPRT_Events (Requirement
4.6, 5.8).

```python
def user_prompt(fs: FactSheet) -> str:
    """Plain-text listing of every Fact_Sheet value already formatted with fmt3 / fmt_pct,
    plus the four headings, TITLE[type], and SYNTH_NOTICE the report must contain."""
```

### 5. Report rendering (Template_Report) and Fact_Check

```python
TITLE = {"promotion": "【升等報告】", "demotion": "【降級報告】",
         "sprt_rejected": "【判定不合格報告】", "sprt_locked": "【鎖定報告】"}
HEADINGS = ("一、發生事項", "二、依據", "三、風險評估與建議", "四、主管核准檢查清單")
REVIEW_HEADING = "四、主管覆核清單"          # fourth heading for demotion Events (Requirement 5.2)

def headings_for(event_type: str) -> tuple:   # used by render_template and fact_check
    return HEADINGS[:3] + (REVIEW_HEADING,) if event_type == "demotion" else HEADINGS
SYNTH_NOTICE = "本報告為合成資料，示範銀行為虛構銀行。"

def render_template(fs: FactSheet) -> str:
    """Build the memo from the Fact_Sheet only (Requirement 5, 7.9) and return "\n".join(lines).
       - line 1: TITLE[type] + task_label
       - headings_for(type) in order, each on its own line, no trailing full stop
       - 一: task label, level_before, level_after, seq, case id (R5.3)
       - 二: statistic vs threshold, diff segments 「草稿：…／行員版：…」, window range + counts;
             when cooldown/capped/pending rows exist, state each count and that those cases were not
             counted toward the statistic (R5.4/5.5); when fs.risk_tier is set, a line
             「風險等級：<risk_tier>」 (R5.16)
       - 三: type-specific text (R5.6 promotion / 5.7 demotion / 5.8 sprt_rejected / 5.9 sprt_locked)
       - 四: items for performance, risk, reliability, guardrail; for sprt_locked an extra
             manager-review item (R5.10/5.11)
       - SYNTH_NOTICE line
       No Markdown (#, **, |, ```), no emoji, no "\r"."""
```

The template names no autonomy level other than `level_before` and `level_after`, so it passes the
level check of `fact_check`.

Section 三 text per type:

- `promotion`: takes effect after supervisor approval; 「L 等級需重新評估」 (R5.6).
- `demotion`: takes effect immediately; auto-send frozen; the A2 auto-sent cases in the Window need
  review; the rule/prompt for each severe category in the Counted_Window needs correction (R5.7).
- `sprt_rejected`: stays at `level_after`; Λ reset to 0; the next `cooldown` non-pending cases are not
  counted toward SPRT; a retake starts from Λ = 0 after the cooldown; `retakes_used` vs `max_retakes`
  (R5.8).
- `sprt_locked`: locked at `level_after` because the retakes are used up; SPRT has stopped
  accumulating; manager review required; a reset is allowed only after a major change (product terms,
  regulation, model, or prompt version) (R5.9).

**Plain-text strings with `\n` (Requirement 3.2, 5.15).** The template joins lines with `"\n"`. A
Model_Report is normalized before the Fact_Check: `"\r\n"` and `"\r"` become `"\n"`, and leading and
trailing whitespace is stripped. The stored value is always that single string; `web/app.js` shows it
in a `white-space: pre-wrap` block, so the line breaks display as-is.

```python
MARKDOWN_TOKENS = ("#", "**", "|", "```")
NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
LEVEL_RE  = re.compile(r"(?<![A-Za-z0-9])A[0-3](?![0-9])")

def allowed_numbers(fs: FactSheet) -> set[str]:
    """NUMBER_RE tokens found in user_prompt(fs) plus those in render_template(fs)."""

def fact_check(report: str, fs: FactSheet) -> list[str]:
    """Return the list of FAILED items (empty == pass). Before matching, the report is NFKC-normalized
       and U+2212 (minus sign) is replaced with '-'.
       Required facts (Requirement 7.1): fmt3(statistic_value), fmt3(threshold), str(seq), case_id,
       level_before, level_after, SYNTH_NOTICE; first line starts with TITLE[type] and contains
       task_label; each of the four HEADINGS is its own line (stripped line == heading, so no trailing
       。/./．) and they appear in order.
       Forbidden content: any MARKDOWN_TOKENS or emoji (7.2); any NUMBER_RE token not in
       allowed_numbers(fs) (7.3); any LEVEL_RE match other than level_before / level_after (7.4)."""
```

Risk tier names such as `L2` contain a digit; because the risk tier appears in `user_prompt(fs)` and
in the template, its digit is in `allowed_numbers(fs)`. Emoji detection uses a small Unicode-range
test (no third-party dependency). `fact_check` returns the failed-item list so the Meta_File can
record exactly which checks failed (Requirement 7.5).

The number check enforces "numbers only from data": the model may only repeat numbers the program
already put in front of it. It cannot catch numbers written as Chinese numerals (三十六件), so the
system prompt requires Arabic digits (Requirement 6.10). The level check stops the model from writing
a level decision of its own. Both checks are conservative: a false alarm only costs a fallback to the
Template_Report. Because `allowed_numbers` includes the template's own numbers and the template names
only `level_before`/`level_after`, the Template_Report always passes (Property 17).

### 6. Bedrock reporter (effectful, injectable)

```python
FATAL_CODES = {"AccessDeniedException", "UnrecognizedClientException", "ValidationException",
               "ResourceNotFoundException", "ExpiredTokenException"}

class Throttle:                      # same contract as evaluator/evaluate.py, clock injected
    def __init__(self, interval: float, *, monotonic=time.monotonic, sleep=time.sleep): ...
    def wait(self) -> None: ...      # guarantees >= interval between successive wait() returns

class BedrockReporter:
    def __init__(self, client, model_id: str, throttle: Throttle): ...
    def write_report(self, fs: FactSheet) -> str:
        """converse(modelId=model_id,
                    system=[{text: SYSTEM_PROMPT}],
                    messages=[{role:'user', content:[{text: user_prompt(fs)}]}],
                    inferenceConfig={'maxTokens': MAX_TOKENS})   # only maxTokens
           throttle.wait() before every request, retries included. One retry on non-fatal error;
           raises BedrockFailed(code, message) after the second non-fatal failure; raises
           FatalBedrockError(code) without retry on FATAL_CODES / NoCredentialsError."""

def make_client(region: str):        # injectable factory
    return boto3.client("bedrock-runtime", region_name=region,
                        config=Config(retries={"total_max_attempts": 1, "mode": "standard"},
                                      read_timeout=60))
```

- The orchestrator catches `FatalBedrockError`, prints the code and the Run_Summary, and returns a
  non-zero status; reports already written stay on disk (Requirement 6.6).
- The clock and sleep are injected into `Throttle` so the test can drive timing deterministically and
  assert ≥1.05 s spacing including retries (Requirements 6.4, 9.14).
- The orchestrator `run(...)` takes an injected `reporter_factory` (plus `monotonic`, `sleep`, `now`).
  The default factory in `main()` builds `BedrockReporter(make_client(args.region), args.model,
  Throttle(MIN_INTERVAL))`; tests pass a factory returning a mock reporter, or a `BedrockReporter`
  wrapping a mock client, so no socket is opened (Requirements 6.3, 9.2). The factory is called lazily
  on the first Event that needs a Model_Report; in `--dry-run` it is never called, so no client is
  created (Requirement 6.9).
- Credentials come only from the boto3 default chain; no keys, tokens, or codes appear in code, output
  files, or printed output. Printed Bedrock errors show only the error code and message
  (Requirements 6.7, 6.8).

`SYSTEM_PROMPT` instructs the model: act as a bank audit writer, use only the numbers in the
Fact_Sheet written as Arabic digits and copy the formatted values verbatim, follow the four-heading
structure and plain-text style of Requirement 5 with one item per line, write Traditional Chinese,
include the synthetic-data notice, emit no Markdown or emoji, add no dates, name no level other than
`level_before`/`level_after`, and make no promotion, demotion, retake, or lock decision
(Requirements 6.2, 6.10).

### 7. Fingerprint, skipping, incremental write

```python
FINGERPRINT_ROW_FIELDS   = ("case_id", "seq", "task_type", "level_before", "level_after",
                            "sprt_lambda", "cusum_s", "sprt_status", "cooldown_left", "retakes_used")
FINGERPRINT_EVENT_FIELDS = ("type", "note")        # never "hash" / "prev_hash"

def fingerprint(trigger_row: dict, fs: FactSheet) -> dict:
    """Built only from the allowlists:
       {f: trigger_row.get(f) for f in FINGERPRINT_ROW_FIELDS}
       | {"event_type": event.get("type"), "event_note": event.get("note")}
       | {"preset": fs.preset,
          "fact_hash": sha256(json.dumps(fact_sheet_to_dict(fs), sort_keys=True,
                                         ensure_ascii=False)).hexdigest()}"""
```

The Fingerprint never iterates over the row or event keys, and `fact_sheet_to_dict(fs)` serializes a
`FactSheet`, which has no Hash_Fields. A change in `event.hash` or `event.prev_hash` alone therefore
leaves the Fingerprint equal, and the rerun skips the Event with no Bedrock call (Requirements 8.8,
8.9). A change in any allowlisted field, the preset, or any Fact_Sheet value (including
`cooldown_left`, `retakes_used`, `event.note`, `sprt_status` alone) changes the Fingerprint and forces
regeneration (Requirements 8.3, 9.13).

```python
@dataclass
class MetaEntry:
    fingerprint: dict
    source: str              # "model" | "template"
    source_label: str        # "模型產生" | "模板備案"
    model_id: str | None     # set only when source == "model"
    generated_at: str        # ISO-8601 UTC
    fact_check_failed: list[str]  # items that failed (empty for passing model / template)
    fallback_reason: str | None   # failed-item summary, or Bedrock error code+message (template only)
```

The Meta_File records, per supported Event, the source code, the display label, the model id for
`model` sources, `generated_at`, and the Fallback_Reason for `template` sources: the list of failed
Fact_Check items, or the Bedrock error code and message after one retry (Requirements 7.5–7.8).

Decision per Event:

- Unsupported_Event → skip, print id + type, count as unsupported; if `data/reports.json` or the
  Meta_File already holds an entry under that id, remove it from both files and report it as an
  Unsupported_Event, outside the stale count (Requirement 3.5).
- Not `--force`, report present in `data/reports.json`, and `meta[id].fingerprint == current` → skip
  (Requirement 8.2).
- Report or meta entry missing, or Fingerprint differs → regenerate (Requirement 8.3).
- `--force` → regenerate every supported Event (Requirement 8.4).
- An id present in `data/reports.json` or the Meta_File but absent from every event id in the current
  Timeline → stale: remove from both files and print the removed id (Requirement 8.5).
- `--dry-run` → ignore the skip rule, build the Fact_Sheet and Template_Report for every supported
  Event, print the Template_Reports, the Unsupported_Event ids and types it skips, the stale ids it
  would remove, and the number of Template_Reports it would produce; write nothing and create no
  client (Requirement 6.9).

```python
def atomic_write_json(path: Path, obj) -> None:
    """Write UTF-8, ensure_ascii=False, indent=2 to a temp file in the same directory,
       then os.replace(tmp, path). An interrupted write leaves the previous file intact."""
```

Both `data/reports.json` and `reports/reports_meta.json` are rewritten after each event is stored, so
an interruption keeps all already-finished reports (Requirements 8.6, 8.7). `data/reports.json` is
always a flat `{event id: str}` object (Requirement 3.2).

### 8. Run summary

After a run that writes files finishes or stops on a Fatal_Error, the tool prints a Run_Summary
(Requirement 10.1). It is computed from the Meta_File and `data/reports.json` as they stand after the
run, plus this-run counters kept by the orchestrator:

- Over all Event ids in `data/reports.json` (including events skipped this run, whose source is read
  from the Meta_File): the number of Reports with source `model` and with source `template` (R10.2);
  each `template` Report's Event id and Fallback_Reason (R10.3); any Report whose id has no Meta_File
  source is counted as source unknown and listed (R10.5).
- For this run only: newly stored `model` count, newly stored `template` count, Fingerprint-skipped
  count, removed stale-id count, and skipped Unsupported_Event count (R10.4).

### 9. Side tasks (separate small components)

These are explicit user requests outside the `reports/` folder (Requirements 11–13). They are small,
one-shot edits, independent of the generator runtime.

- **`requirements.txt`** (Requirement 11): append one line `boto3>=1.35`, leaving the existing lines
  unchanged.
- **`.kiro/steering/product.md`** (Requirement 12):
  - §6.1: state that both gates (A0→A1 and A1→A2) use the `strict` preset (p1 = 2%, p0 = 10%,
    α = β = 5%) and that the old `handoff` preset (5%/25% for A0→A1) is not adopted (R12.2).
  - §七 rule 3: replace with the reject → Λ 歸零 → 冷卻 50 件（pending 不算）→ 重考 rule, max 2
    retakes per level, 3rd rejection → `sprt_locked`, locked at the level, SPRT stops, manager review,
    reset only after a major change (R12.1).
  - §八 爭議款類 line: replace 「Λ 歸零；之後 31 件無錯，不會升到 A2」 with the 50-case cooldown after
    the rejection at dispute case 39, the remaining 31 dispute cases all within the cooldown so no
    retake happens, and the task ending at A1 (R12.3).
  - §八 「做」 column: add three items, as new table rows (「做」 cell filled, 「不做」 cell empty) or as
    bullets directly below the table: 稽核紀錄 hash chain（每個事件有 prev_hash / hash，可驗證是否被
    竄改；`python -m engine.audit_chain`）; 鎖定 → 主管覆核 → 重置示範線
    （`data/demo_reset_timeline.json`，事件編號 D01–D06，獨立於主線 E01–E05）; ROI 效益試算（只算工時、
    參數為假設值、不換算金額） (R12.4).
  - All existing §八 table rows and all other content stay unchanged (R12.5). The edit is checked by
    reviewing `git diff` of the file.
- **`evaluator/evaluate.py`** (Requirement 13): change `report()` so the expected severity map uses
  each case's `seeded_severity` (`expected = {c["id"]: c["seeded_severity"] for c in cases}`) instead
  of `c["eval"]["severity"]`, and change the module docstring line
  「- 跑完印出每件 AI 判斷 vs cases.json 裡 eval 標準答案的對照與準確率。」 so it names
  `seeded_severity`（埋點標準答案） instead of the `eval` 標準答案. No other line changes.

### 10. Chinese labels, reliability cutoff, review heading

```python
CATEGORY_LABEL = {"deadline_error": "期限錯誤", "improper_promise": "不當承諾", "amount_error": "金額錯誤",
                  "fact_error": "事實錯誤", "pii": "洩漏個資", "tone": "語氣", "format": "格式"}
SEVERITY_LABEL = {"none": "無錯", "minor": "輕微", "severe": "嚴重", "pending": "待人工確認"}
LABEL_GUIDE    = "code→名稱、…"   # joined from both maps, appended to SYSTEM_PROMPT (Requirement 7.11)
CODE_RE        = ...              # word-bounded match of any Label_Map code

def cat_label(code) -> str:   # "" / "ok" -> 「未分類」; unknown code -> code as stored
def sev_label(sev) -> str:
```

- The Label_Map is the only place codes map to names. `render_template` uses `cat_label` and
  `sev_label` for category counts, the severe-case lines, the trigger-case judgement, and the
  section-三 recommendations; the Fact_Sheet keeps the raw codes, so facts and fingerprints are
  unaffected (Requirement 5.17).
- `fact_check` fails a report containing a `CODE_RE` match that the Template_Report does not contain,
  so a raw code that comes from the data itself never causes a false alarm (Requirement 7.10).
- Reliability cutoff: `evaluator_reliability` keeps only AI_Evaluated_Cases with `seq <= max_seq`
  for both the task scope and the all-task scope. The checklist item opens with 「統計範圍：序號不超過第
  N 件（觸發案件）的 AI 評估案件，不使用事件發生後的資料」. When no AI case falls in that range the
  unavailable statement names the same range (Requirements 4.8, 5.18). A consequence: an early event
  with no severe case before it reports the binary kappa as 「無法計算」.
- Review heading: `headings_for("demotion")` returns 「四、主管覆核清單」 as the fourth heading; the
  Fact_Check uses the same function, so the model is checked against the heading it was given
  (Requirement 5.2).

### 11. Output limit and diagnostics (Requirement 14)

The model returns a `reasoningContent` block (empty text plus a signature) before the `text` block, and
its reasoning tokens count toward `maxTokens`. At 1500 the reasoning could use up the budget, leaving the
text empty, so every Fact_Check item failed. `MAX_TOKENS` is therefore 4000.

```python
def response_info(resp: dict) -> dict:
    # {stop_reason, input_tokens, output_tokens, block_types, text_chars} from a converse response

def debug_event(args, *, data_dir=DATA_DIR, client=None, out=print) -> int:
    # one converse call for args.debug_event, no retry, no file writes; prints every content block,
    # stopReason, token counts, elapsed time and the Fact_Check result; exit 1 if the id is not a
    # supported event, exit 2 on a Bedrock error
```

- `BedrockReporter.write_report` keeps `last_info = response_info(resp)` and joins only `text`
  blocks. A response with `stopReason == "max_tokens"` counts as a non-fatal failure
  (code `max_tokens`), so it is retried once and then falls back with that reason (14.2, 14.3).
- The orchestrator stores `last_info` as the Meta_File field `bedrock` and appends it to a Fact_Check
  Fallback_Reason (14.4).
- `main()` dispatches to `debug_event` when `--debug-event` is set, otherwise to `run` (14.5, 14.6).
- `--only`: `run` regenerates the listed supported Events regardless of the Fingerprint, counts the
  others as `not_selected` without touching their entries, skips stale and unsupported cleanup, and
  warns about ids that are not supported Events (14.7).

## Data Models

Authoritative field shapes come from `docs/contract.md`. The generator reads `timeline.json` (§2) and
`cases.json` (§1), and writes `reports.json` (§3) plus the sidecar `reports/reports_meta.json`.

`data/reports.json` (shape only):

```json
{
  "<event id>": "【降級報告】<task label>\n一、發生事項\n...\n本報告為合成資料，示範銀行為虛構銀行。"
}
```

Each value is one plain-text string; lines are separated by `\n`; there are no nested objects or
extra keys, so 線 B's dashboard and `web/build_data.py` read it unchanged.

`reports/reports_meta.json` (shape only; every value in angle brackets comes from the Trigger_Row,
the Fact_Sheet, or the run):

```json
{
  "<event id>": {
    "fingerprint": {
      "case_id": "<case id>", "seq": "<seq>", "task_type": "<task type>",
      "level_before": "A2", "level_after": "A1",
      "sprt_lambda": "<sprt_lambda>", "cusum_s": "<cusum_s>", "sprt_status": "<sprt_status>",
      "cooldown_left": "<cooldown_left>", "retakes_used": "<retakes_used>",
      "event_type": "demotion", "event_note": "<event.note>",
      "preset": "<preset>", "fact_hash": "<sha256 of the Fact_Sheet>"
    },
    "source": "template",
    "source_label": "模板備案",
    "model_id": null,
    "generated_at": "<ISO-8601 UTC>",
    "fact_check_failed": [],
    "fallback_reason": "ThrottlingException: <message>",
    "bedrock": {"stop_reason": "<stopReason>", "input_tokens": "<n>", "output_tokens": "<n>",
                "block_types": ["reasoningContent", "text"], "text_chars": "<n>"}
  }
}
```

The fingerprint object never contains `hash` or `prev_hash`. Unsupported_Events have no entry in
either file.

The concrete events, their seqs, case counts, and statistic values are whatever the engine produces
from the current `data/cases.json` under the chosen preset; the generator and its tests derive all of
these at run time, so no event id, seq, count, or statistic value is written into the design or the
tests.

## Error Handling

| Condition | Handling | Requirement |
|---|---|---|
| `timeline.json`/`cases.json` missing or invalid JSON | `SystemExit` (non-zero) naming the file, before any output write | 2.5 |
| Timeline `case_id` not in cases | `SystemExit` naming the case id (+ event id for a Trigger_Row), before creating the client | 2.6 |
| No AI_Evaluated_Cases | `Reliability.available = False`; reports state 資料不可用; run continues | 2.7 |
| `TASK_RISK` missing, not a mapping, or no entry for the task | no Risk_Tier; section 二 omits the line; run continues | 2.9 |
| Unsupported `event.type` (incl. `reset`, missing, null, non-string) | skip, print id + type, no report, same exit status; stored entries under that id removed | 3.3, 3.4, 3.5 |
| Bedrock non-fatal error | retry once (throttled); still failing → Template_Report + error code/message as fallback reason | 6.5, 7.6 |
| Bedrock Fatal_Error / `NoCredentialsError` | `FatalBedrockError` → print the error code and the Run_Summary, exit non-zero; reports already written are kept | 6.6, 10.1 |
| Model output fails Fact_Check | store Template_Report, record failed items as fallback reason | 7.5 |
| Model output uses `\r\n` | normalized to `\n` before Fact_Check and storage | 5.15 |
| Interrupted write | temp file + `os.replace`; previous file intact | 8.7 |

The deterministic Template_Report is the safety net: by construction it satisfies Requirement 5 and
passes the Fact_Check, so every supported event always gets a valid memo regardless of model behavior
(Requirement 7.9).

### Known limitation: Window after a `reset` row

The engine applies a `reset` before processing the case on the same row, so that row's case
contributes to the next SPRT accumulation. The Window definition in `requirements.md` starts at the
row after the Prior_Event_Row, so for the first SPRT_Event after a `reset` the Window omits that one
contributing case and Property 6 would not hold. The main line has no `reset` events and the demo line
is out of scope, so the design follows the requirement as written, and the Λ cross-check (Property 6,
Requirement 9.5) runs on Timelines without `reset` events. The `reset` fixture of Requirement 9.18 is
kept short enough that no SPRT_Event follows the reset. If reports for reset lines are added later,
the Window rule should start at the Prior_Event_Row itself when its type is `reset`.

## Testing Strategy

Offline `unittest` in `reports/test_generate_reports.py`, run as
`python -m unittest reports.test_generate_reports` from the repository root, no network, no
credentials (Requirement 9.1). The Bedrock client is always a mock; the clock/sleep are injected
(Requirements 9.2, 9.14). Property tests use generator loops over `random.Random(seed)` inside
`unittest` (no new dependency), at least 100 iterations each, tagged
`Feature: audit-report-generator, Property N: <title>`. No Bedrock call happens inside a property body.

**No hard-coded real-data facts.** No test asserts a literal event id, seq, case id, case count, or
statistic value taken from the real `data/` files (Requirement 9.3). Expectations come from:

- **Synthetic_Fixtures**: a small set of cases in a temporary directory, with the Timeline produced by
  `engine.run.process(cases, config, resets=...)` under a chosen `EngineConfig`: `PRESETS[name]`, or a
  custom config with a small `RetestPolicy.cooldown`/`max_retakes` (rejection plus cooldown rows, or
  `sprt_locked`) or a `max_level` that caps a task below A2 (Capped_Rows). Behavior tests (fallback,
  fatal error, skipping, regeneration, stale removal, Unsupported_Event handling, Meta_File contents,
  Run_Summary) use these fixtures and leave the real `data/reports.json` and
  `reports/reports_meta.json` unchanged (Requirement 9.4).
- **Real-data tests**: load `data/cases.json`, `data/timeline.json`, and the Engine_Config, and derive
  every expected value at run time, asserting structure and rules only.

Statistic cross-checks (Requirements 9.5, 9.6), on the real data and on fixtures without `reset`:

- For every SPRT_Event, the sum of `gate_for(level_before).llr(is_error)` over the Counted_Window
  cases equals the Trigger_Row `sprt_lambda` within 1e-4.
- For every `demotion` Event, `max(0, S + cusum.llr(is_error))` folded over the Counted_Window cases
  from 0 ends at the Trigger_Row `cusum_s` within 1e-4.

Targeted fixtures and example tests:

- Rejection followed by Cooldown_Rows: no later Counted_Window contains them; the reported count
  equals the Window rows with `sprt_status == "cooldown"` (9.8).
- `sprt_locked`: 【鎖定報告】, lower SPRT threshold, section-三 lock statements, manager-review item (9.9).
- No AI_Evaluated_Cases: unavailable statement (9.10).
- Hash-only change: copy a stored fixture timeline, replace `event.hash`/`event.prev_hash` with other
  strings, rerun without `--force`: Fingerprint equal, zero mock calls, stored Report unchanged (9.17).
- Unsupported events: fixture with a `reset` from the `resets` argument plus one event whose `type` is
  set to an arbitrary unknown string after `process()`; the run returns status 0, prints each id with
  its type, stores no Report for them, and the stale count excludes them (9.18).
- Demo line unread: patch `builtins.open` / `Path.open` to record paths and assert none equals
  `data/demo_reset_timeline.json`, and assert no Report key starts with `D` (9.19).
- `max_level` cap below A2: Capped_Rows excluded from the Counted_Window; reported count equals rows
  with `sprt_status == "capped"` (9.20).
- Written `data/reports.json`: every value is a `str`; every Template_Report has `\n` between the
  title line and the headings (9.21).

Other tests: CLI defaults and overrides incl. `--preset` (1.3–1.6); loader errors (2.5, 2.6); risk
tier present / attribute missing / entry missing (2.9); Threshold selection per event type (9.7);
Evaluator_Reliability counts vs an independent count (9.10); fact-check fail or Bedrock failure →
Template_Report + non-empty Fallback_Reason (9.11); Fatal_Error stops and keeps reports (9.12); skip /
Fingerprint mismatch (`cooldown_left`, `retakes_used`, `event.note` alone) / `--force` / stale removal
(9.13); throttle spacing with a mocked clock (9.14); every Template_Report passes the Fact_Check
(9.15); Run_Summary totals equal counts from the written files (9.16). The side tasks
(Requirements 11–13) are checked by reviewing the diff, not by the Test_Suite.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a
system, a formal statement about what the system should do. Properties serve as the bridge between
human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Fact_Sheet values come from the Trigger_Row

For any Timeline row holding a supported Event, the Fact_Sheet `seq`, `case_id`, `task_type`,
`level_before`, `level_after`, and `event_note` equal that row's values; `statistic_value` equals the
row's `sprt_lambda` for `promotion`, `sprt_rejected`, and `sprt_locked` and the row's `cusum_s` for
`demotion`; and for SPRT_Events the Retake_Status `retakes_used` and `cooldown_left` equal the row's
values.

**Validates: Requirements 2.4, 4.6**

### Property 2: Report keys equal the supported-event ids and values are plain strings

For any Timeline, after a non-dry run the set of keys in `data/reports.json` equals the set of
`event.id` of rows whose `event.type` is `promotion`, `demotion`, `sprt_rejected`, or `sprt_locked`,
and every value is a `str`.

**Validates: Requirements 3.1, 3.2**

### Property 3: Unsupported event types never produce a report and never raise

For any Timeline in which some events have a `type` outside the Supported_Event_Types (any string,
`reset`, missing, or null), and for any pre-existing `data/reports.json` and Meta_File, a run completes
without raising and with the same exit status as the same run with those events removed, prints a line
containing each such event's id and type, stores no Report or Meta_File entry under those ids
(removing any pre-existing entry), and does not count those ids as stale.

**Validates: Requirements 3.3, 3.4, 3.5**

### Property 4: Threshold selection matches event type

For any supported Event type and any `level_before` below A2, `select_threshold` returns
`gate_for(level_before).upper` for `promotion`, `gate_for(level_before).lower` for `sprt_rejected`
and `sprt_locked`, and `cusum.h` for `demotion`, for every preset in `engine.config.PRESETS`.

**Validates: Requirements 2.3, 4.2**

### Property 5: Window partition into counted, cooldown, capped, and pending

For any Timeline produced by `engine.run.process` and any supported Event, every Window row has the
Event's `task_type` and a `seq` greater than the Prior_Event_Row seq (or any seq when none) and no
greater than the Trigger_Row seq; for a `demotion` every Window row has `level_before == "A2"`; the
Cooldown_Rows, Capped_Rows, and Pending_Rows are disjoint; `counted + cooldown + capped + pending`
equals the Window row count; and the Counted_Window is exactly the rows whose `sprt_status` is neither
`cooldown` nor `capped` and whose case Effective_Severity is not `pending`.

**Validates: Requirements 4.3, 4.4**

### Property 6: SPRT Λ equals the summed log-likelihood over the Counted_Window

For any Timeline without `reset` events produced by `engine.run.process` under any `EngineConfig`,
and any SPRT_Event in it, the sum of `gate_for(level_before).llr(is_error)` over the Counted_Window
cases equals the Trigger_Row `sprt_lambda` within 1e-4, where `is_error` is
`effective_severity(case) == "severe"`.

**Validates: Requirements 4.3, 4.4**

### Property 7: CUSUM S equals the recursion over the Counted_Window

For any Timeline produced by `engine.run.process` and any `demotion` Event in it, folding
`S ← max(0, S + cusum.llr(is_error))` over the Counted_Window cases from `S = 0` ends at the
Trigger_Row `cusum_s` within 1e-4.

**Validates: Requirements 4.3, 4.5**

### Property 8: Severe listing matches the Counted_Window

For any `demotion` Event, the Fact_Sheet severe list contains exactly the Counted_Window cases whose
Effective_Severity is `severe`, each with its `seq`, case id, `eval.category`, and `eval.reason`, and
`a2_count` equals the number of Window rows with `level_before == "A2"`.

**Validates: Requirements 4.5**

### Property 9: Diff segments reconstruct the final text

For any draft and final strings, interleaving the unchanged runs with the `final` side of each diff
segment in order reproduces the staff final text exactly.

**Validates: Requirements 4.7**

### Property 10: Reliability uses the answer key, over AI cases, excluding pending

For any set of cases (with `eval_source` of `ai`, `seeded`, or absent), Evaluator_Reliability is
computed only over cases whose `eval_source` is `ai`, compares `effective_severity(case)` against
`seeded_severity`, counts agreement and kappa only over pairs whose AI judgement is not `pending`,
reports an excluded-pending count equal to the number of `pending` AI judgements among those cases,
and is marked unavailable exactly when no case has `eval_source == "ai"`.

**Validates: Requirements 2.7, 2.8, 4.8**

### Property 11: Cohen's kappa matches the standard definition

For any confusion matrix over a fixed label set, `cohen_kappa` equals `(po − pe)/(1 − pe)` computed by
an independent reference implementation when `pe < 1`, and returns `"無法計算"` when `pe == 1`.

**Validates: Requirements 4.9**

### Property 12: Numeric formatting is fixed-precision

For any finite float, the statistic/threshold/kappa formatter produces exactly three decimal places
and the rate formatter produces exactly one decimal place followed by a percent sign; a kappa recorded
as "無法計算" is emitted unchanged.

**Validates: Requirements 4.9, 4.11**

### Property 13: Risk tier comes only from engine configuration

For any `TASK_RISK` value (a mapping with or without the Event's task type, a non-mapping, or an
absent attribute), the Fact_Sheet `risk_tier` equals the mapping's entry for the task type when present
and `None` otherwise; the Template_Report section 「二、依據」 contains that risk tier name when it is
not `None` and contains no risk tier line when it is `None`.

**Validates: Requirements 2.9, 4.12, 5.16**

### Property 14: Hash fields never affect facts, prompts, templates, or the Fingerprint

For any Timeline and any supported Event, replacing `event.hash` and `event.prev_hash` (of that event
or of any other event) with arbitrary strings leaves the Fact_Sheet, `user_prompt(fs)`,
`render_template(fs)`, and the Fingerprint unchanged, and none of these contains any of the hash
strings.

**Validates: Requirements 4.13, 8.8**

### Property 15: Template structure and style

For any supported Event, the Template_Report's first line starts with the title label for its type
(【升等報告】/【降級報告】/【判定不合格報告】/【鎖定報告】) and contains the task label; the four section
headings 「一、發生事項」「二、依據」「三、風險評估與建議」「四、主管核准檢查清單」 each appear on their own
line in that order with no trailing full stop; the title, headings, and items are separated by `\n`
with no `\r`; the report includes the section-一 facts, the section-二 statistic, threshold, diffs,
window counts, and the not-counted statement whenever cooldown, capped, or pending rows exist, the
type-specific section-三 statements, the four checklist items plus a manager-review item for
`sprt_locked`, and the synthetic-data notice; and it contains no Markdown syntax
(`#`, `**`, `|`, ```` ``` ````) or emoji.

**Validates: Requirements 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 5.10, 5.11, 5.12, 5.13, 5.14, 5.15**

### Property 16: Fact_Check completeness

For any Fact_Sheet, a report containing all required facts (title line, formatted statistic, formatted
threshold, seq, case id, `level_before`, `level_after`, the four headings on their own lines in order,
and the synthetic-data notice) and no forbidden content passes the Fact_Check; removing any single
required fact, appending a full stop to a heading, or swapping two headings makes it fail.

**Validates: Requirements 7.1**

### Property 17: Every Template_Report passes the Fact_Check

For any supported Event in any Timeline produced by `engine.run.process`, running the Fact_Check on
that Event's Template_Report returns no failed items.

**Validates: Requirements 7.9**

### Property 18: Fact_Check rejects forbidden content

For any report that otherwise passes the Fact_Check, inserting any Markdown token
(`#`, `**`, `|`, ```` ``` ````), an emoji character, a number absent from `allowed_numbers(fs)`, or an
autonomy level other than `level_before`/`level_after` makes the Fact_Check fail.

**Validates: Requirements 7.2, 7.3, 7.4**

### Property 19: Bedrock requests are spaced by the rate limit

For any sequence of Bedrock requests with any pattern of non-fatal failures and retries, driven by a
mocked clock, each request's start time is at least 1.05 seconds after the previous request's start
time.

**Validates: Requirements 6.4**

### Property 20: Fingerprint governs skip and regenerate

For any Event already stored with an equal Fingerprint (including the case where only its Hash_Fields
changed since the stored run), a rerun without `--force` leaves the stored Report unchanged and makes
no Bedrock call; for any Event whose value of any allowlisted Fingerprint field, preset, or Fact_Sheet
differs from the stored one (including `cooldown_left`, `retakes_used`, `event.note`, or `sprt_status`
alone), or whose Report or Meta_File entry is missing, the rerun regenerates the Report.

**Validates: Requirements 8.2, 8.3, 8.9**

### Property 21: Stale ids are removed from both files

For any Event id present in `data/reports.json` or the Meta_File but absent from every event id in the
current Timeline, a non-dry run removes that id from both files and counts it as stale.

**Validates: Requirements 8.5**

### Property 22: Run_Summary totals match the stored files

For any run that writes files, the Run_Summary `model` and `template` totals equal the counts of those
sources over all Event ids in `data/reports.json` after the run (sources read from the Meta_File, with
missing-source ids counted and listed as unknown), every `template` id is listed with its
Fallback_Reason, and the this-run counters equal the number of Reports newly stored as `model`, newly
stored as `template`, skipped by Fingerprint, removed as stale, and skipped as Unsupported_Events.

**Validates: Requirements 10.2, 10.3, 10.4, 10.5**

### Property 23: Atomic JSON write round-trips

For any JSON-serializable mapping with non-ASCII strings, `atomic_write_json` followed by reloading
the file yields an equal mapping, the file bytes are UTF-8 with non-ASCII characters unescaped, and a
failure raised during the write leaves the previous file contents intact.

**Validates: Requirements 8.7**
