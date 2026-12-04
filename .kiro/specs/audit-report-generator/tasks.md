# Implementation Plan: Audit Report Generator

## Overview

Feature freeze is tonight 21:00, so the plan follows the user's priority order: side tasks → core path → Bedrock → Fingerprint/skip/stale/Run_Summary → final checkpoint. Three small side edits come first (`requirements.txt`, `.kiro/steering/product.md`, `evaluator/evaluate.py`). Then the core path: one Python 3.13 module `reports/generate_reports.py` (stdlib + boto3/botocore) that loads the main-line timeline, classifies events, computes the Fact_Sheet, renders the Template_Report, runs the Fact_Check, and writes `data/reports.json` plus `reports/reports_meta.json` (Report_Source and Fallback_Reason) atomically after each Event. The core path ends in a checkpoint where `--dry-run` prints the main-line Template_Reports and a mocked run writes a `reports.json` that `web/build_data.py` reads. After that comes the throttled Bedrock reporter, and last the Fingerprint, skip/regenerate/stale removal, and the full Run_Summary.

File scope:
- Side tasks only: `requirements.txt`, `.kiro/steering/product.md`, `evaluator/evaluate.py`.
- All other code: `reports/__init__.py`, `reports/generate_reports.py`, `reports/test_generate_reports.py`.
- Never edit `engine/`, `app/`, `tests/`, `web/`, `analysis/`, `docs/contract.md`, `data/timeline.json`, `data/cases.json`, `data/eval_results.json`, or `data/demo_reset_timeline.json`. Importing from `engine`, `evaluator.generate_data`, and `web.build_data` (read-only) is allowed.

Testing rules:
- Stdlib `unittest` only: `python -m unittest reports.test_generate_reports` from the repo root, no network, no AWS credentials. Every top-level task ends by running this suite.
- `hypothesis` is not installed. Property tests use a `random.Random(seed)` loop (≥100 iterations), print the seed on failure, and carry the docstring tag `Feature: audit-report-generator, Property N: <title>` with the design's property numbers (1–23).
- No assertion contains a literal event id, seq, case id, case count, or statistic value from the real data. Real-data tests derive expectations at test time; behavior tests use Synthetic_Fixtures whose Timeline comes from `engine.run.process(cases, config[, resets])`.
- Tests write only inside `tempfile.TemporaryDirectory()`; the real `data/reports.json` and `reports/reports_meta.json` stay untouched.
- No real Bedrock calls: `run()` always gets an injected `reporter_factory` returning a mock reporter or a `BedrockReporter` over a mock client, and the clock/sleep are virtual.
- Known limitation (design, accepted): the Window after a `reset` row omits the case on the reset row, so the Λ cross-check (Property 6, Requirement 9.5) runs only on Timelines without `reset` events, and the `reset` fixture of Requirement 9.18 has no SPRT_Event after the reset. The main line has no `reset`; the demo line is out of scope.

## Tasks

- [x] 1. Side tasks outside `reports/` (independent, small, do first)
  - [x] 1.1 Add `boto3` to `requirements.txt`
    - Append exactly one line `boto3>=1.35`; keep every existing line unchanged; add no other package
    - _Requirements: 11.1_

  - [x] 1.2 Update `.kiro/steering/product.md` to the current engine rules and Demo scope
    - Targeted string replacements only; keep the front matter (`---` / `inclusion: always` / `---`) intact; save as UTF-8 without BOM
    - §6.1: both gates (A0→A1 and A1→A2) use the `strict` preset, p1 = 2%, p0 = 10%, α = β = 5%; the old `handoff` preset (5%/25% for A0→A1) is not adopted
    - §七 rule 3: replace with 判不合格 → 留在原等級、Λ 歸零，接下來冷卻 50 件（pending 不算）不計入 SPRT，之後 Λ 從 0 重考；每個等級最多重考 2 次，第 3 次判不合格產生 `sprt_locked` 事件、鎖定在該等級、SPRT 停止累積、需主管覆核（重大變更後才可重置）
    - §八 爭議款類 line: replace 「Λ 歸零；之後 31 件無錯，不會升到 A2」 with: after the rejection at dispute case 39 the task enters a 50-case cooldown, the remaining 31 dispute cases all fall inside the cooldown so no retake happens, and the task ends at A1
    - §八 Demo 範圍 「做」 column: add three new table rows (「不做」 cell empty) or bullets directly below the table: 稽核紀錄 hash chain（每個事件有 prev_hash / hash，可驗證是否被竄改；`python -m engine.audit_chain`）; 鎖定 → 主管覆核 → 重置示範線（`data/demo_reset_timeline.json`，事件編號 D01–D06，獨立於主線 E01–E05）; ROI 效益試算（只算工時、參數為假設值、不換算金額）
    - Keep every existing table row and all other content unchanged; check with `git diff`
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5_

  - [x] 1.3 Switch the expected answer in `evaluator/evaluate.py` `report()` to `seeded_severity`
    - Replace `expected = {c["id"]: c["eval"]["severity"] for c in cases}` with `expected = {c["id"]: c["seeded_severity"] for c in cases}`
    - Replace the docstring line 「- 跑完印出每件 AI 判斷 vs cases.json 裡 eval 標準答案的對照與準確率。」 with 「- 跑完印出每件 AI 判斷 vs cases.json 裡 seeded_severity（埋點標準答案）的對照與準確率。」
    - Change nothing else; confirm the file still parses (`python -m py_compile evaluator/evaluate.py`). The reports suite does not exist yet at this point, so there is nothing else to run
    - _Requirements: 13.1, 13.2, 13.3_

- [x] 2. Core path: package skeleton, inputs, event classification, and the Fact_Sheet
  - [x] 2.1 Create the package, CLI, input loading, and thresholds
    - `reports/__init__.py` with a one-line docstring; `reports/generate_reports.py` with a Traditional Chinese module docstring (usage `python -m reports.generate_reports [--force] [--dry-run] [--model ID] [--region R] [--preset NAME]`, the `$env:PYTHONIOENCODING = "utf-8"` fallback)
    - Constants per design (`DEFAULT_MODEL`, `DEFAULT_REGION`, `MIN_INTERVAL = 1.05`, `MAX_TOKENS`, `SUPPORTED_EVENT_TYPES`, `SPRT_EVENT_TYPES`, `VALID_SEVERITY`, `NOT_COUNTED_STATUS`, `TIMELINE_FILE`, `CASES_FILE`, repo-root paths for `data/` and `reports/reports_meta.json`); no constant or string for the demo reset timeline path
    - Imports: repo root on `sys.path` only if missing; `PRESETS`, `DEFAULT_PRESET`, `LEVELS` from `engine.config`; `TASK_LABEL` from `engine.run`; `TASK_RULES` from `evaluator.generate_data` with an `importlib.util` file-path fallback (no `evaluator/__init__.py`)
    - `parse_args(argv=None)`: `--force`, `--dry-run`, `--model`, `--region`, `--preset` (`choices=sorted(PRESETS)`, default `DEFAULT_PRESET`)
    - `effective_severity(case)` (no warning print), `fmt3`, `fmt_pct` (pass `"無法計算"` through)
    - `Thresholds`, `RetestView` (`getattr` defaults), `Inputs` (incl. `task_risk`), `load_inputs(data_dir, preset)`: open only `data_dir / TIMELINE_FILE` and `data_dir / CASES_FILE`; missing file or invalid JSON → `SystemExit` naming the file; unmatched `case_id` → `SystemExit` naming the case id and, for a Trigger_Row, the Event id; `task_risk = dict(raw) if isinstance(raw, Mapping) else {}` with `raw = getattr(engine.config, "TASK_RISK", None)`
    - `select_threshold(event_type, level_before, th)`: upper for `promotion`, lower for `sprt_rejected`/`sprt_locked`, `cusum_h` for `demotion`; `risk_tier_for(task_type, task_risk)`
    - _Requirements: 1.1, 1.3, 1.4, 1.5, 1.6, 2.1, 2.2, 2.3, 2.5, 2.6, 2.9, 4.2, 4.11_

  - [x] 2.2 Implement `classify_event`, window, counts, diff, reliability, guardrail, and `build_fact_sheet`
    - `classify_event(row)`: `None` for `event is None`; otherwise `(kind, event_id, event_type)` with `"supported"` only when `event.get("type")` is a `str` in `SUPPORTED_EVENT_TYPES`, else `"unsupported"` (missing, null, non-string, `reset`, any unknown string); `.get()` only, never raises
    - `select_window(trigger_row, timeline)`: same-task rows after the Prior_Event_Row (any non-null `event`, any type) through the Trigger_Row; `demotion` keeps only `level_before == "A2"` rows; no SPRT/CUSUM reimplementation
    - `window_counts(window_rows, cases_by_id) -> WindowCounts` with `seq_lo`, `seq_hi`, `total`, `cooldown`, `capped`, `pending`, `counted`, `by_severity`, `severe_by_category`, `minor_by_category`, `a2_count`; Cooldown_Rows / Capped_Rows by `sprt_status` (`NOT_COUNTED_STATUS`), Pending_Rows by Effective_Severity, Counted_Window = none of these; severe list over the Counted_Window
    - `DiffSegment`, `diff_segments(draft, final)` with char-level `difflib.SequenceMatcher(None, draft, final, autojunk=False)`
    - `cohen_kappa` (`"無法計算"` when pe == 1 or no pairs), `ReliabilityScope`, `Reliability`, `evaluator_reliability(cases_sorted, task_type)` over `eval_source == "ai"` only (missing field excluded), against `seeded_severity`, pending excluded and counted, `task` and `all` scopes; `available=False` when no AI_Evaluated_Cases
    - `guardrail_state(level_after, event_type)`, `RetakeStatus` (SPRT_Events only), `FactSheet` (incl. `risk_tier`, `event_note`, `preset`), `build_fact_sheet(trigger_row, inputs, timeline)` reading the allowlisted Trigger_Row names only (Statistic and level fields straight from the row), and `fact_sheet_to_dict(fs)` (`dataclasses.asdict`, no `hash`/`prev_hash`)
    - _Requirements: 2.4, 2.7, 2.8, 3.3, 4.1, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9, 4.10, 4.12, 4.13_

  - [x] 2.3 Write the test module scaffolding and core fact tests
    - Own fixture helper inside `reports/test_generate_reports.py` (do not edit `tests/`): build cases (`id`, `seq`, `task_type`, `agent_draft`, `staff_final`, `seeded_severity`, `eval` severity/category/reason, optional `eval_source`) from a compact severity spec, run `engine.run.process(cases, config, resets=...)`, write `cases.json` / `timeline.json` into a `TemporaryDirectory`
    - Fixture builders by rule: promotion to A2 then demotion; `sprt_rejected` followed by cooldown rows (custom `RetestPolicy(cooldown=small)`); `sprt_locked` (small `max_retakes`); capped rows (`EngineConfig(max_level=((task, "A1"),))`); pending cases; no AI_Evaluated_Cases
    - Tests: CLI defaults/overrides and unknown `--preset` → `SystemExit`; loader errors name the file / case id / Event id and write nothing; Risk_Tier present / `TASK_RISK` missing / non-mapping / entry missing (patch `engine.config`) (2.9); `classify_event` on supported types, `reset`, unknown string, missing, null, and non-string `type`; threshold selection for every preset, level, and Supported_Event_Type against the Engine_Config, and for every real Event (9.7); cooldown rows never in a later Counted_Window and `counts.cooldown` equals the Window rows with `sprt_status == "cooldown"` (9.8); capped rows excluded from the Counted_Window and `counts.capped` equals the capped Window rows, using `select_window`/`window_counts` with the last capped row as the window end (9.20); reliability counts equal an independent count over the real data and `available is False` without AI cases (9.10); `fact_sheet_to_dict` has no Hash_Fields
    - Run `python -m unittest reports.test_generate_reports`
    - _Requirements: 9.1, 9.3, 9.4, 9.7, 9.8, 9.10, 9.20, 1.3, 1.4, 1.5, 1.6, 2.5, 2.6, 2.9, 3.3, 4.13_

  - [x] 2.4 Write test that SPRT Λ equals the summed log-likelihood over the Counted_Window
    - **Property 6: SPRT Λ equals the summed log-likelihood over the Counted_Window**
    - Every SPRT_Event in the real timeline (`DEFAULT_PRESET`) and in every Synthetic_Fixture without `reset` events (known limitation): `sum(gate_for(level_before).llr(sev == "severe"))` over the Counted_Window equals the Trigger_Row `sprt_lambda` within 1e-4
    - **Validates: Requirements 4.3, 4.4, 9.5**

  - [x] 2.5 Write test that CUSUM S equals the recursion over the Counted_Window
    - **Property 7: CUSUM S equals the recursion over the Counted_Window**
    - Every `demotion` Event in the real timeline and in every Synthetic_Fixture: folding `S = max(0, S + cusum.llr(sev == "severe"))` from 0 over the Counted_Window ends at the Trigger_Row `cusum_s` within 1e-4
    - Run `python -m unittest reports.test_generate_reports`
    - **Validates: Requirements 4.3, 4.5, 9.6**

  - [ ]* 2.6 Write property test for Fact_Sheet values
    - **Property 1: Fact_Sheet values come from the Trigger_Row**
    - **Validates: Requirements 2.4, 4.6**

  - [ ]* 2.7 Write property test for threshold selection
    - **Property 4: Threshold selection matches event type**
    - **Validates: Requirements 2.3, 4.2**

  - [ ]* 2.8 Write property test for window partition
    - **Property 5: Window partition into counted, cooldown, capped, and pending**
    - **Validates: Requirements 4.3, 4.4**

  - [ ]* 2.9 Write property test for severe listing
    - **Property 8: Severe listing matches the Counted_Window**
    - **Validates: Requirements 4.5**

  - [ ]* 2.10 Write property test for diff reconstruction
    - **Property 9: Diff segments reconstruct the final text**
    - **Validates: Requirements 4.7**

  - [ ]* 2.11 Write property test for reliability scope and pending exclusion
    - **Property 10: Reliability uses the answer key, over AI cases, excluding pending**
    - **Validates: Requirements 2.7, 2.8, 4.8**

  - [ ]* 2.12 Write property test for Cohen's kappa
    - **Property 11: Cohen's kappa matches the standard definition**
    - **Validates: Requirements 4.9**

  - [ ]* 2.13 Write property test for numeric formatting
    - **Property 12: Numeric formatting is fixed-precision**
    - **Validates: Requirements 4.9, 4.11**

- [x] 3. Core path: template, Fact_Check, orchestrator, `data/reports.json`, and Meta_File sources
  - [x] 3.1 Implement `render_template`, `user_prompt`, `allowed_numbers`, and `fact_check`
    - `TITLE`, `HEADINGS`, `SYNTH_NOTICE`, `MARKDOWN_TOKENS`, `NUMBER_RE`, `LEVEL_RE` per design
    - `render_template(fs)`: title line, four headings on their own lines without trailing full stop, section contents of Requirement 5 (一: task label, levels, seq, case id; 二: Statistic vs Threshold via `fmt3`, 「風險等級：<risk_tier>」 when present, diffs 「草稿：…／行員版：…」, Window range and counts, cooldown/capped/pending counts and that they were not counted, demotion severe list and A2 count; 三: type-specific statements incl. 「L 等級需重新評估」 and 「不限次數」 when `max_retakes is None`; 四: performance, risk, reliability (or the unavailable statement), guardrail, plus a manager-review item for `sprt_locked`), `SYNTH_NOTICE`; joined with `"\n"`; no Markdown, emoji, `\r`, or level other than `level_before`/`level_after`
    - `user_prompt(fs)`: `fact_sheet_to_dict(fs)` values already formatted with `fmt3`/`fmt_pct`, plus the four headings, `TITLE[type]`, and `SYNTH_NOTICE`
    - `fact_check(report, fs) -> list[str]` (empty = pass): NFKC + U+2212 → `-`; required facts, first-line title, headings as whole lines in order, notice; fails on Markdown tokens, emoji (stdlib Unicode-range check), numbers outside `allowed_numbers(fs)`, other `A0`–`A3` levels; each failed item named
    - _Requirements: 2.7, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 5.10, 5.11, 5.12, 5.13, 5.14, 5.15, 5.16, 7.1, 7.2, 7.3, 7.4, 7.9_

  - [x] 3.2 Implement `atomic_write_json`, `MetaEntry`, `run(...)`, and `main()` (template and injected-reporter path)
    - `atomic_write_json(path, obj)`: UTF-8, `ensure_ascii=False`, `indent=2`, temp file in the same directory, `os.replace`; temp file removed on failure
    - `MetaEntry` (fingerprint field added in task 6): `source` (`model`/`template`), `source_label` (「模型產生」/「模板備案」), `model_id` (model only), `generated_at` (ISO-8601 UTC from injected `now`), `fact_check_failed`, `fallback_reason` (template only)
    - `run(args, *, data_dir, reports_path, meta_path, reporter_factory, monotonic, sleep, now)` returns an exit status; loads inputs before any write or reporter creation; loads existing `reports.json` and Meta_File if present
    - Iterate Timeline rows in order through `classify_event`: an Unsupported_Event is skipped with a printed line `略過不支援的事件：<id>（type=<type>）`, no effect on exit status; any stored entry under that id is removed from both files and reported as an Unsupported_Event (3.5); build the Fact_Sheet before any reporter call
    - `--dry-run`: build and print the Template_Report for every supported Event, print skipped Unsupported_Event ids/types, print the count of Template_Reports (total and per type); never call `reporter_factory`; write nothing
    - Non-dry run: create the reporter lazily via `reporter_factory`; normalize reporter text (`\r\n`/`\r` → `\n`, strip) → `fact_check`; pass → store as `model` with `model_id`; fail → store the Template_Report as `template` with the failed items as Fallback_Reason; `BedrockFailed(code, message)` → store the Template_Report with code and message as Fallback_Reason; after each stored Report write `reports.json` (string values keyed by `event.id`, no other keys) and then the Meta_File via `atomic_write_json`
    - Until task 6 lands every non-dry run regenerates all supported Events and prints a one-line count of model and template Reports
    - `main(argv=None)`: reconfigure stdout/stderr to UTF-8 when available, `parse_args`, call `run` with the real paths and a placeholder `reporter_factory` (replaced by the Bedrock default in 5.1), `sys.exit` with its status; `if __name__ == "__main__": main()`
    - _Requirements: 1.2, 2.2, 3.1, 3.2, 3.3, 3.4, 3.5, 4.1, 5.15, 6.9, 7.5, 7.6, 7.7, 7.8, 8.6, 8.7_

  - [x] 3.3 Write test that every Template_Report passes the Fact_Check
    - **Property 17: Every Template_Report passes the Fact_Check**
    - Every supported Event in the real timeline (read-only) and in every Synthetic_Fixture: `fact_check(render_template(fs), fs) == []`, line 1 holds `TITLE[type]` and the task label, and newlines separate the title line and the headings
    - **Validates: Requirements 7.9, 9.15, 9.21, 5.1, 5.15**

  - [x] 3.4 Write orchestrator tests for the core path
    - `sprt_locked` fixture: Report starts with 【鎖定報告】, contains `fmt3(gate_for(level_before).lower)` from the fixture config, the section-三 lock statements, and the manager-review checklist item (9.9)
    - No-AI fixture: every Report contains the unavailable statement (9.10)
    - Mock reporter returning text missing the formatted Statistic, or with a number outside `allowed_numbers(fs)` chosen at test time → stored Template_Report, Meta_File `source == "template"`, 「模板備案」, non-empty Fallback_Reason naming the item; mock reporter returning the Template_Report text (with `\r\n`) → `source == "model"`, 「模型產生」, `model_id` set, stored text has no `\r` (9.11 fact-check part, 7.5, 7.7, 7.8)
    - Fixture with a `reset` Event (via `resets=`, no SPRT_Event after it) and one Event whose `event.type` is set to an arbitrary unknown string in the temp `timeline.json`, plus pre-seeded entries under both ids in both files: exit status 0, each skipped id printed with its type, no Report or Meta_File entry left under them (9.18, 3.5)
    - Demo timeline unread: no stored key starts with `D`, and patching `open`/`Path.open` shows no path equal to `data/demo_reset_timeline.json` (9.19)
    - Written `reports.json` values are all `str`, keys equal the supported-event ids, and `web.build_data.build(cases, DEFAULT_PRESET, timeline, reports, results)` on the temp files returns `data["reports"]` equal to the written file (9.21, 3.2)
    - `--dry-run` with a `reporter_factory` that raises if called: no exception, one Template_Report printed per supported Event, count line equals that number computed from the fixture timeline, no file written (6.9)
    - Run `python -m unittest reports.test_generate_reports`
    - _Requirements: 9.2, 9.4, 9.9, 9.10, 9.11, 9.18, 9.19, 9.21, 3.2, 3.3, 3.4, 3.5, 6.9, 7.5, 7.7, 7.8_

  - [ ]* 3.5 Write property tests for template structure and risk tier
    - **Property 15: Template structure and style**
    - **Property 13: Risk tier comes only from engine configuration**
    - **Validates: Requirements 5.1–5.15, 2.9, 4.12, 5.16**

  - [ ]* 3.6 Write property test for Fact_Check completeness
    - **Property 16: Fact_Check completeness**
    - **Validates: Requirements 7.1**

  - [ ]* 3.7 Write property test for forbidden-content rejection
    - **Property 18: Fact_Check rejects forbidden content**
    - **Validates: Requirements 7.2, 7.3, 7.4**

  - [ ]* 3.8 Write property tests for report keys and unsupported events
    - **Property 2: Report keys equal the supported-event ids and values are plain strings**
    - **Property 3: Unsupported event types never produce a report and never raise**
    - **Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.5**

  - [ ]* 3.9 Write property test for atomic JSON round-trip
    - **Property 23: Atomic JSON write round-trips**
    - **Validates: Requirements 8.7**

- [x] 4. Checkpoint - Core path works
  - Run `python -m unittest reports.test_generate_reports`; all tests pass
  - Run `python -m reports.generate_reports --dry-run`; it prints one Template_Report per supported Event in `data/timeline.json` (confirm the count against the file, not a fixed number) and writes nothing
  - The mocked non-dry run in 3.4 shows that a written `reports.json` is readable by `web/build_data.py` and that the Meta_File records source and Fallback_Reason
  - Ensure all tests pass, ask the user if questions arise.

- [x] 5. Bedrock reporter
  - [x] 5.1 Implement `Throttle`, `BedrockReporter`, error types, `make_client`, and the default `reporter_factory`
    - `Throttle(interval, *, monotonic, sleep)`: `wait()` before every attempt, ≥ `MIN_INTERVAL` (1.05 s) between request starts including retries
    - `FATAL_CODES` per design plus `NoCredentialsError` → `FatalBedrockError(code)` without retry; other errors retried once, then `BedrockFailed(code, message)`
    - `SYSTEM_PROMPT` (Traditional Chinese): only Fact_Sheet numbers as Arabic digits copied verbatim, structure and style of Requirement 5, synthetic-data notice, no Markdown/emoji, no dates, no level other than `level_before`/`level_after`, no promotion/demotion/retake/lock decision
    - `write_report(fs)`: `client.converse(modelId, system, messages=[user_prompt(fs)], inferenceConfig={"maxTokens": MAX_TOKENS})`; no `temperature` or other inference keys
    - `make_client(region)`: lazy `import boto3`, `Config(retries={"total_max_attempts": 1, "mode": "standard"}, read_timeout=60)`; default credential chain only; never print credentials
    - `main()` passes a default `reporter_factory` building `BedrockReporter(make_client(args.region), args.model, Throttle(MIN_INTERVAL))`; in `run`, `FatalBedrockError` → print the code and return non-zero, keeping Reports already written; dry-run never calls the factory
    - _Requirements: 1.5, 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8, 6.10, 7.6_

  - [x] 5.2 Write Bedrock reporter tests with mock clients and a virtual clock
    - Request start times (mock client failing once with a non-fatal `ClientError`, then succeeding, over several Fact_Sheets) are each ≥ 1.05 s apart, retry included (9.14)
    - Non-fatal error twice → stored Template_Report, Meta_File Fallback_Reason holds code and message, exactly two `converse` calls (9.11)
    - Fixture with ≥2 supported Events: first succeeds, then `AccessDeniedException` → non-zero status, code printed, first Report still in the temp `reports.json`; repeat with `NoCredentialsError` (9.12)
    - `inferenceConfig == {"maxTokens": MAX_TOKENS}`, `modelId` equals `--model`; patched `boto3.client` receives `total_max_attempts == 1` and the `--region` value (skip if boto3 is missing)
    - Run `python -m unittest reports.test_generate_reports`
    - _Requirements: 9.2, 9.11, 9.12, 9.14, 1.5, 6.1, 6.3, 6.4, 6.5, 6.6, 7.6_

  - [ ]* 5.3 Write property test for request spacing
    - **Property 19: Bedrock requests are spaced by the rate limit**
    - **Validates: Requirements 6.4**

- [x] 6. Fingerprint, skip/regenerate, stale removal, and Run_Summary
  - [x] 6.1 Implement `fingerprint`, the skip rule, stale removal, and `run_summary`
    - `FINGERPRINT_ROW_FIELDS`, `FINGERPRINT_EVENT_FIELDS`; `fingerprint(trigger_row, fs)`: allowlist only (row fields, `event_type`, `event_note`, `preset`, `fact_hash` = sha256 of `json.dumps(fact_sheet_to_dict(fs), sort_keys=True, ensure_ascii=False)`); `hash`/`prev_hash` never read
    - Add `fingerprint` to `MetaEntry` and store it for every generated Report
    - Skip when not `--force`, the Report exists, and the stored Fingerprint equals the current one (no reporter call); regenerate when the Report or Meta_File entry is missing or the Fingerprint differs; `--force` regenerates all; remove the "regenerate everything" interim behavior from 3.2
    - Remove ids absent from every event id in the current Timeline from both files and print them, counted as stale; Unsupported_Event ids stay outside the stale count; `--dry-run` prints the stale ids it would remove and writes nothing
    - `run_summary(reports, meta, counters)`: totals over all ids in `reports.json` by Meta_File source, each `template` id with its Fallback_Reason, ids without a source counted as unknown and listed, this-run counters (new model, new template, skipped, stale removed, Unsupported_Events skipped); replaces the one-line count and is printed at the end of every non-dry run, including the Fatal_Error stop
    - _Requirements: 6.9, 8.1, 8.2, 8.3, 8.4, 8.5, 8.8, 8.9, 10.1, 10.2, 10.3, 10.4, 10.5_

  - [x] 6.2 Write tests for fingerprints, skipping, stale removal, and Run_Summary
    - Second run with unchanged inputs: every Event skipped, zero `converse` calls, files unchanged; changing only `cooldown_left`, only `retakes_used`, or only `event.note` of one Trigger_Row regenerates only that Event; deleting its Report or Meta_File entry also regenerates only it; `--force` regenerates all; a pre-seeded id absent from the timeline is removed from both files and printed (9.13)
    - Changing only `hash`/`prev_hash` leaves the Fingerprint equal, and a rerun skips with zero calls and an unchanged Report (9.17)
    - `reset` / unknown-type fixture with pre-seeded entries: those ids are not counted in the stale-removal counter (9.18)
    - Mixed run (passing, Fact_Check-failing, one pre-seeded Report without a Meta_File entry): printed totals, template id list, unknown list, and this-run counters equal counts recomputed from the temp files and the mock call log (9.16); the Fatal_Error path also prints the Run_Summary (10.1)
    - Run `python -m unittest reports.test_generate_reports`
    - _Requirements: 9.4, 9.13, 9.16, 9.17, 9.18, 8.9, 10.1_

  - [ ]* 6.3 Write property tests for fingerprint-governed skipping and hash invariance
    - **Property 20: Fingerprint governs skip and regenerate** (incl. hash-only change skipped with zero Bedrock calls)
    - **Property 14: Hash fields never affect facts, prompts, templates, or the Fingerprint**
    - **Validates: Requirements 8.2, 8.3, 8.8, 8.9, 4.13**

  - [ ]* 6.4 Write property test for stale id removal
    - **Property 21: Stale ids are removed from both files**
    - **Validates: Requirements 8.5**

  - [ ]* 6.5 Write property test for Run_Summary totals
    - **Property 22: Run_Summary totals match the stored files**
    - **Validates: Requirements 10.2, 10.3, 10.4, 10.5**

- [x] 7. Final checkpoint - Offline verification
  - Run `python -m unittest reports.test_generate_reports`; all tests pass with no network and no AWS credentials
  - Run `python -m unittest discover -s tests -t .` (線 B suite, read-only); report any failure without editing `tests/`, `engine/`, `app/`, or `web/`
  - Run `python -m reports.generate_reports --dry-run`; one Template_Report per supported Event in `data/timeline.json`, count line matching the file, `data/reports.json` and `reports/reports_meta.json` unchanged
  - Run `git status --porcelain`; changes are limited to `requirements.txt`, `.kiro/steering/product.md`, `evaluator/evaluate.py`, `reports/`, `.kiro/specs/`, and (only if the user ran the real generation) `data/reports.json`
  - Do not run the real Bedrock generation; the user runs `python -m reports.generate_reports` in their own terminal with AWS CLI temporary credentials
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Sub-tasks marked `*` are optional property tests and can be skipped before the freeze. Unstarred test sub-tasks (2.3, 2.4, 2.5, 3.3, 3.4, 5.2, 6.2) are required because Requirement 9 mandates those checks.
- All 23 design properties are covered: required tasks carry Properties 6, 7, 17; optional tasks carry the rest (3.5, 3.8, and 6.3 each hold two properties to keep the task count small).
- Side tasks 1.1–1.3 touch different files from each other and from `reports/`, so they run in the first wave with 2.1.
- `run()` takes an injected `reporter_factory` from task 3.2 onward, so the core path is testable with a mock before the Bedrock reporter exists; task 5.1 only supplies the real default.
- The Meta_File (source, label, model id, generation time, Fallback_Reason) is part of the core path per the requirements' delivery priority; task 6 only adds the Fingerprint, skip rule, stale removal, and the full Run_Summary.
- Property tests use seeded `random.Random` loops because `hypothesis` is not installed; add no test dependency to `requirements.txt`.
- No task calls real Bedrock or runs git commit/push.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2", "1.3", "2.1"] },
    { "id": 1, "tasks": ["2.2"] },
    { "id": 2, "tasks": ["2.3", "3.1"] },
    { "id": 3, "tasks": ["2.4", "3.2"] },
    { "id": 4, "tasks": ["2.5"] },
    { "id": 5, "tasks": ["2.6"] },
    { "id": 6, "tasks": ["2.7"] },
    { "id": 7, "tasks": ["2.8"] },
    { "id": 8, "tasks": ["2.9"] },
    { "id": 9, "tasks": ["2.10"] },
    { "id": 10, "tasks": ["2.11"] },
    { "id": 11, "tasks": ["2.12"] },
    { "id": 12, "tasks": ["2.13"] },
    { "id": 13, "tasks": ["3.3"] },
    { "id": 14, "tasks": ["3.4"] },
    { "id": 15, "tasks": ["3.5"] },
    { "id": 16, "tasks": ["3.6"] },
    { "id": 17, "tasks": ["3.7"] },
    { "id": 18, "tasks": ["3.8"] },
    { "id": 19, "tasks": ["3.9"] },
    { "id": 20, "tasks": ["4"] },
    { "id": 21, "tasks": ["5.1"] },
    { "id": 22, "tasks": ["5.2"] },
    { "id": 23, "tasks": ["5.3", "6.1"] },
    { "id": 24, "tasks": ["6.2"] },
    { "id": 25, "tasks": ["6.3"] },
    { "id": 26, "tasks": ["6.4"] },
    { "id": 27, "tasks": ["6.5"] },
    { "id": 28, "tasks": ["7"] }
  ]
}
```
