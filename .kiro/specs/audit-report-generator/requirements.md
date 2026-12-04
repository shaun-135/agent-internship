# Requirements Document

## Introduction

The Audit Report Generator is the 線 A component that turns each level-related event in `data/timeline.json` (promotion, demotion, SPRT rejection, SPRT lock) into a plain-text audit memo for supervisors and auditors, and writes the memos to `data/reports.json` as specified in `docs/contract.md` §3. The program computes every number deterministically from the timeline, the cases, and the engine configuration. The LLM (Amazon Bedrock, model `us.anthropic.claude-sonnet-5`) only writes prose around those fixed facts and never decides levels. When the model output fails the strict fact check, or Bedrock fails after one retry, the program falls back to a deterministic template memo built from the same facts, and records in a sidecar file which reports are 「模型產生」 and which are 「模板備案」, with the fallback reason.

Engine rules followed by this tool (teammate commits up to 67d27ae, `engine/config.py`, `docs/contract.md` §2):
- Both SPRT gates use the `strict` preset, which equals the L2 gate of `engine.config.RISK_TIERS`; `engine.config.TASK_RISK` maps both `inquiry` and `dispute` to `L2` on the main line.
- After an SPRT rejection the task type stays at its level, Λ resets to 0, and the next `RetestPolicy.cooldown` non-pending cases are not counted toward SPRT (`sprt_status` = `cooldown`). Each level allows `RetestPolicy.max_retakes` retakes, and the rejection after that produces a `sprt_locked` event that locks the level and stops SPRT until manager review.
- `sprt_status` `capped` marks a row where the task type has reached the maximum level its risk tier allows (`EngineConfig.cap_for(task)`) and stops accumulating promotion evidence. The main line never has `capped` rows; the generator treats them like `cooldown` rows.
- Every timeline event now carries `event.prev_hash` and `event.hash`, a SHA-256 chain over `{id, seq, case_id, task_type, type, level_before, level_after, note, prev_hash}`. Changing one character of an earlier event changes every later hash. Nobody edits `data/timeline.json` by hand.
- A new event type `reset` (major change, back to A0) exists only on the separate demo line `data/demo_reset_timeline.json` (event ids `D01`–`D06`). The main line never has it. Reports for the demo line are out of scope.
- `data/cases.json` `eval` holds the AI evaluator result merged by `engine/merge_eval.py`, with `eval_source` (`ai` or `seeded`) and optional `eval_model`; `seeded_severity` is the answer key.

The current synthetic data produces five main-line events (E01–E05) and no `sprt_locked` event. A teammate may change thresholds and rerun the engine, so event ids, event positions, case counts, and statistic values can change. The generator and its tests depend only on rules and on values read or recomputed from the data at run time.

The web page needs no change: `web/build_data.py` reads `data/reports.json`, `web/app.js` shows `D.reports[id]` escaped in a `white-space: pre-wrap` block, and `web/report.js` marks the events that have a report. Reports therefore stay plain text with line breaks and no Markdown.

Files in scope:
- 線 A code and outputs: `reports/__init__.py`, `reports/generate_reports.py`, `reports/test_generate_reports.py`, `reports/reports_meta.json` (generated), `data/reports.json` (generated).
- Explicit user requests outside the `reports/` folder: `requirements.txt` (add one `boto3>=1.35` line, a shared file), `.kiro/steering/product.md` (update to the current engine rules and Demo scope), `evaluator/evaluate.py` (change the comparison source and the docstring line that describes it).

No other files are created or modified, in particular nothing in `engine/`, `app/`, `tests/`, `web/`, `analysis/`, `scripts/`, `docs/contract.md`, `data/cases.json`, `data/timeline.json`, or `data/demo_reset_timeline.json`.

Out of scope: changes to engine logic, changes to web or app rendering, changes to contract field names, reports for the demo line (`data/demo_reset_timeline.json`, D-prefixed events), the human blind-label layer, A3, and any real customer data.

### Delivery priority

Feature freeze is 12/4 (tonight) 21:00. Every requirement stays in scope; the order of delivery is:

- **Core path (deliver first):** the main-line Reports can be produced and the web page can read `data/reports.json`. This covers Requirement 1, Requirement 2, Requirement 3, Requirement 4, Requirement 5, Requirement 6 (Bedrock calls under the 1 request per second limit, including `--dry-run` in criterion 6.9), Requirement 7 (fact check and template fallback, with Report_Source and Fallback_Reason in the Meta_File), writing `data/reports.json` (Requirement 8 criteria 6 and 7), and the Test_Suite criteria of Requirement 9 that cover these requirements.
- **Later (after the core path works):** Requirement 8 criteria 1–5 and 8–9 (Fingerprint, skip rule, stale removal, hash exclusion), Requirement 10 Run_Summary details, and the Test_Suite criteria of Requirement 9 that cover them.
- **Side tasks (independent of the generator, any time before the freeze):** Requirement 11, Requirement 12, Requirement 13.

## Glossary

- **Report_Generator**: The program `reports/generate_reports.py`, run as `python -m reports.generate_reports` from the repository root.
- **Bedrock_Client**: The boto3 `bedrock-runtime` client the Report_Generator uses to call the `converse` API.
- **Timeline**: The array in `data/timeline.json` (the main line) produced by the engine; one row per processed case, with fields `seq`, `case_id`, `task_type`, `level_before`, `level_after`, `sprt_lambda`, `cusum_s`, `sprt_status`, `cooldown_left`, `retakes_used`, and `event`.
- **Demo_Reset_Timeline**: The file `data/demo_reset_timeline.json`, a separate demo line with D-prefixed event ids produced by `engine.demo_reset`; outside the Report_Generator inputs.
- **Event**: A Timeline row whose `event` field is not null; identified by `event.id` and typed by `event.type`. The `event` object also holds `note`, `prev_hash`, and `hash`. All Event types share one id sequence.
- **Supported_Event_Type**: One of `promotion`, `demotion`, `sprt_rejected`, `sprt_locked`.
- **Unsupported_Event**: An Event whose `event.type` is not a Supported_Event_Type, for example `reset`.
- **Hash_Fields**: The Event fields `event.hash` and `event.prev_hash` of the audit hash chain.
- **SPRT_Event**: An Event whose type is `promotion`, `sprt_rejected`, or `sprt_locked`.
- **Trigger_Row**: The Timeline row that holds the Event.
- **Trigger_Case**: The case in `data/cases.json` whose `id` equals the Trigger_Row `case_id`.
- **Preset**: The engine configuration name selected by the `--preset` option, defaulting to `engine.config.DEFAULT_PRESET`; the Engine_Config is `engine.config.PRESETS[Preset]`.
- **Engine_Config**: The `EngineConfig` object for the Preset, containing the two SPRT gates, the CUSUM parameters, `retest` (the Retest_Policy), and `max_level`.
- **Retest_Policy**: `Engine_Config.retest`, with `cooldown` (number of non-pending cases excluded from SPRT after a rejection) and `max_retakes` (number of retakes allowed per level).
- **Risk_Tier**: The value of `engine.config.TASK_RISK[task_type]` for the Event's task type (for example `L2`), read with `getattr` so that a missing `TASK_RISK` or a missing task entry yields no Risk_Tier.
- **Engine_Thresholds**: The SPRT upper threshold log((1−β)/α) and lower threshold log(β/(1−α)) of `Engine_Config.gate_for(level_before)` for the Event's `level_before`, and the CUSUM threshold `Engine_Config.cusum.h`.
- **Statistic**: For SPRT_Events, the Trigger_Row `sprt_lambda` (Λ); for `demotion` Events, the Trigger_Row `cusum_s` (S).
- **Threshold**: The Engine_Thresholds value matching the Event type: SPRT upper threshold for `promotion`, SPRT lower threshold for `sprt_rejected` and `sprt_locked`, CUSUM `h` for `demotion`.
- **Effective_Severity**: The severity of a case as the engine treats it: `eval.severity` trimmed and lower-cased, with any value outside `none`, `minor`, `severe`, `pending` treated as `pending`, matching `engine.run.normalize_severity`.
- **Prior_Event_Row**: The latest Timeline row of the same task type as the Event, with `seq` lower than the Trigger_Row `seq`, whose `event` is not null.
- **Window**: The Timeline rows of the Event's task type, in `seq` order, starting at the row after the Prior_Event_Row (or at the first row of that task type when no Prior_Event_Row exists) and ending at the Trigger_Row inclusive; for `demotion` Events, restricted further to rows whose `level_before` is `A2` (the A2 period).
- **Cooldown_Rows**: Window rows whose `sprt_status` is `cooldown`.
- **Capped_Rows**: Window rows whose `sprt_status` is `capped`.
- **Pending_Rows**: Window rows whose case has Effective_Severity `pending`.
- **Counted_Window**: The Window rows excluding Cooldown_Rows, Capped_Rows, and Pending_Rows; for SPRT_Events these are the cases that contributed to the Trigger_Row Λ, and for `demotion` Events these are the cases that contributed to the Trigger_Row S.
- **Window_Counts**: The Window seq range, the number of Window rows, the number of Cooldown_Rows, the number of Capped_Rows, the number of Pending_Rows, the number of Counted_Window rows, the Counted_Window counts per Effective_Severity (`none`, `minor`, `severe`), and the Counted_Window counts per `eval.category` for `severe` and for `minor` cases.
- **Retake_Status**: For SPRT_Events, the Trigger_Row `retakes_used` (rejections so far at the current level), the Trigger_Row `cooldown_left`, `Retest_Policy.max_retakes`, and `Retest_Policy.cooldown`.
- **AI_Evaluated_Cases**: The cases in `data/cases.json` whose `eval_source` equals `ai`.
- **Label_Map**: The single table of Chinese display names in `reports/generate_reports.py`, shared by the Template_Report, the Fact_Check, and the model system prompt. Error categories: `deadline_error` 期限錯誤, `improper_promise` 不當承諾, `amount_error` 金額錯誤, `fact_error` 事實錯誤, `pii` 洩漏個資, `tone` 語氣, `format` 格式. Severities: `none` 無錯, `minor` 輕微, `severe` 嚴重, `pending` 待人工確認.
- **Evaluator_Reliability**: Metrics comparing Effective_Severity against `seeded_severity` over AI_Evaluated_Cases: agreement rate, three-class Cohen's kappa over `none`/`minor`/`severe`, binary Cohen's kappa over severe versus non-severe, severe true positives, severe false negatives, severe false positives, the count of seeded `minor` cases judged `none`, the number of AI_Evaluated_Cases compared, and the count of `pending` results excluded from the metrics.
- **Guardrail_State**: A fixed description of human oversight derived from the Event's `level_after` and Event type: A0 drafts are not sent; A1 every item is human-reviewed before sending; A2 auto-send with spot checks; after a `demotion`, auto-send is frozen and every item is human-reviewed; after a `sprt_locked` Event, the task type is locked at `level_after`, SPRT stops accumulating, and a manager review is required.
- **Fact_Sheet**: The deterministic set of facts the Report_Generator computes for one Event: event id, event type, `event.note`, task type, task label from `engine.run.TASK_LABEL`, Risk_Tier when present, Preset, seq, case id, `level_before`, `level_after`, Statistic name and value, Threshold, Window_Counts, Retake_Status for SPRT_Events, Trigger_Case draft, staff final, text differences and `eval` fields, task rules from `evaluator.generate_data.TASK_RULES`, Evaluator_Reliability, and Guardrail_State. The Fact_Sheet contains no Hash_Fields.
- **Report**: The plain-text audit memo stored as the string value for an Event id in `data/reports.json`, with lines separated by newline characters.
- **Model_Report**: A Report written by the Bedrock model from the Fact_Sheet.
- **Template_Report**: A Report built by deterministic string formatting from the Fact_Sheet only, without the model.
- **Report_Source**: The origin of a stored Report: `model` (displayed as 「模型產生」) for a Model_Report that passed the Fact_Check, or `template` (displayed as 「模板備案」) for a Template_Report.
- **Fallback_Reason**: For a Report with Report_Source `template`, the list of failed Fact_Check items, or the Bedrock error code and message after one retry.
- **Fact_Check**: The deterministic validation of a Model_Report described in Requirement 7.
- **Meta_File**: The sidecar file `reports/reports_meta.json`, an object keyed by Event id that stores the Fingerprint, Report_Source, Fallback_Reason, and generation details of each Report. All Report metadata lives in the Meta_File, outside `data/reports.json`.
- **Fingerprint**: For one Event, a value computed only from the Trigger_Row values `event.type`, `event.note`, `case_id`, `seq`, `task_type`, `level_before`, `level_after`, `sprt_lambda`, `cusum_s`, `sprt_status`, `cooldown_left`, `retakes_used`, the Preset name, and, as a design option, a hash of the Fact_Sheet. The Fingerprint excludes the Hash_Fields.
- **Run_Summary**: The text the Report_Generator prints at the end of a run that writes files, described in Requirement 10.
- **Fatal_Error**: A botocore `NoCredentialsError`, or a `ClientError` whose code is one of `AccessDeniedException`, `UnrecognizedClientException`, `ValidationException`, `ResourceNotFoundException`, `ExpiredTokenException`.
- **Test_Suite**: The `unittest` module `reports/test_generate_reports.py`.
- **Synthetic_Fixture**: A small set of cases and the matching Timeline built inside a test in a temporary directory, with the Timeline produced by calling `engine.run.process` on those cases with an `EngineConfig` (and, where a test needs a `reset` Event, a `resets` argument) chosen by the test.
- **Steering_File**: The file `.kiro/steering/product.md`.
- **Evaluator_Script**: The file `evaluator/evaluate.py`.

## Requirements

### Requirement 1: Invocation and file scope

**User Story:** As the 線 A developer, I want a single command that builds all audit reports inside my own folders, so that I can regenerate reports without touching 線 B files.

#### Acceptance Criteria

1. THE Report_Generator SHALL run as `python -m reports.generate_reports` from the repository root, with a `reports/__init__.py` package file present.
2. THE Report_Generator SHALL write output files only to `data/reports.json` and `reports/reports_meta.json`.
3. THE Report_Generator SHALL accept the command-line options `--force`, `--dry-run`, `--model <model id>`, `--region <region>`, `--preset <name>`, `--only <event ids>`, and `--debug-event <event id>` (Requirement 14).
4. THE Report_Generator SHALL use the model id `us.anthropic.claude-sonnet-5` and the region `us-west-2` when `--model` and `--region` are omitted.
5. WHERE the `--model` or `--region` option is given, THE Report_Generator SHALL use the given value for all Bedrock_Client calls in that run.
6. THE Report_Generator SHALL accept for `--preset` only the names in `engine.config.PRESETS` and use `engine.config.DEFAULT_PRESET` when `--preset` is omitted.

### Requirement 2: Input loading

**User Story:** As the 線 A developer, I want the generator to read the same main-line data and configuration the engine used, so that every number in a report matches the dashboard.

#### Acceptance Criteria

1. WHEN a run starts, THE Report_Generator SHALL load `data/timeline.json` and `data/cases.json` as UTF-8 JSON.
2. THE Report_Generator SHALL use `data/timeline.json` as the only Timeline source and leave the Demo_Reset_Timeline unread.
3. THE Report_Generator SHALL read Engine_Thresholds and Retest_Policy from the Engine_Config of the Preset, task labels from `engine.run.TASK_LABEL`, and task rules from `evaluator.generate_data.TASK_RULES`.
4. THE Report_Generator SHALL take the Statistic value, `level_before`, `level_after`, `seq`, `case_id`, `task_type`, `sprt_status`, `cooldown_left`, `retakes_used`, and `event.note` of each Event from the Trigger_Row without recomputing the engine statistics.
5. IF `data/timeline.json` or `data/cases.json` is missing or contains invalid JSON, THEN THE Report_Generator SHALL exit with a non-zero status and a message naming the file, before writing any output file.
6. IF a Timeline row's `case_id` has no matching case in `data/cases.json`, THEN THE Report_Generator SHALL exit with a non-zero status and a message naming the case id and, for a Trigger_Row, the Event id, before any Bedrock_Client call.
7. IF `data/cases.json` contains no AI_Evaluated_Cases, THEN THE Report_Generator SHALL state in each Report that Evaluator_Reliability data is unavailable and continue the run.
8. THE Report_Generator SHALL treat a case without an `eval_source` field as a case outside AI_Evaluated_Cases.
9. THE Report_Generator SHALL read the Risk_Tier of each Event's task type from `engine.config.TASK_RISK` with `getattr`, and treat a missing `TASK_RISK` attribute or a missing task entry as no Risk_Tier.

### Requirement 3: Event selection and report keys

**User Story:** As a supervisor, I want one audit memo per level-related event, including locked task types, so that each decision on the dashboard and each required manager review has a written basis.

#### Acceptance Criteria

1. THE Report_Generator SHALL produce one Report for each Event whose `event.type` is a Supported_Event_Type.
2. THE Report_Generator SHALL store each Report in `data/reports.json` as one plain-text string value keyed by the Event's `event.id`, matching `docs/contract.md` §3, with no other keys or nested objects in `data/reports.json`.
3. IF an Event is an Unsupported_Event, THEN THE Report_Generator SHALL skip the Event, print a line naming the Event id and `event.type`, and continue with the next Event.
4. WHEN a run processes one or more Unsupported_Events, THE Report_Generator SHALL produce no Report for those Events and finish with the same exit status as a run without Unsupported_Events.
5. IF `data/reports.json` or the Meta_File contains an entry keyed by the id of an Unsupported_Event in the current Timeline, THEN THE Report_Generator SHALL remove the entry from both files and report the id as an Unsupported_Event, outside the stale-removal count of Requirement 8.

### Requirement 4: Deterministic fact computation

**User Story:** As an auditor, I want every number in a report computed by the program under the current engine rules, so that the LLM cannot introduce wrong figures and the counted cases match the statistic.

#### Acceptance Criteria

1. WHEN processing an Event, THE Report_Generator SHALL build the Fact_Sheet for the Event before any Bedrock_Client call for that Event.
2. THE Report_Generator SHALL select the Threshold as the SPRT upper threshold of `gate_for(level_before)` for `promotion` Events, the SPRT lower threshold of `gate_for(level_before)` for `sprt_rejected` and `sprt_locked` Events, and CUSUM `h` for `demotion` Events.
3. THE Report_Generator SHALL derive the Window, Cooldown_Rows, Capped_Rows, Pending_Rows, and Counted_Window of each Event from the Timeline rows (`event`, `level_before`, `sprt_status`) and the Effective_Severity of the matching cases, without reimplementing the SPRT or CUSUM update.
4. THE Report_Generator SHALL compute Window_Counts for each Event, with the per-severity and per-category counts taken over the Counted_Window only.
5. WHEN processing a `demotion` Event, THE Report_Generator SHALL list in the Fact_Sheet each `severe` case in the Counted_Window with its seq, case id, `eval.category`, and `eval.reason`, and the number of Window rows processed at level A2.
6. WHEN processing an SPRT_Event, THE Report_Generator SHALL include the Retake_Status in the Fact_Sheet.
7. THE Report_Generator SHALL include in the Fact_Sheet the Trigger_Case `agent_draft`, `staff_final`, the text segments that differ between the two, and the Trigger_Case `eval.severity`, `eval.category`, and `eval.reason`.
8. THE Report_Generator SHALL compute Evaluator_Reliability over the AI_Evaluated_Cases of the Event's task type and over all AI_Evaluated_Cases, in both scopes using only cases whose seq is less than or equal to the Trigger_Row seq, excluding `pending` results from agreement and kappa and reporting the excluded count.
9. IF a Cohen's kappa has an expected agreement equal to 1, THEN THE Report_Generator SHALL record that kappa as "無法計算" instead of a number.
10. THE Report_Generator SHALL derive the Guardrail_State from the Event's `level_after` and Event type.
11. THE Report_Generator SHALL format Statistic and Threshold values with 3 decimal places, kappa values with 3 decimal places, and rates as percentages with 1 decimal place.
12. WHERE a Risk_Tier exists for the Event's task type, THE Report_Generator SHALL include the Risk_Tier name in the Fact_Sheet, taken from `engine.config.TASK_RISK` without any value supplied by the model.
13. THE Report_Generator SHALL build the Fact_Sheet without the Hash_Fields.

### Requirement 5: Report content and style

**User Story:** As a supervisor, I want a short memo in a fixed structure, so that I can check the basis and approve or act on the event.

#### Acceptance Criteria

1. THE Report_Generator SHALL start each Report with a title line containing the Event type label (【升等報告】 for `promotion`, 【降級報告】 for `demotion`, 【判定不合格報告】 for `sprt_rejected`, or 【鎖定報告】 for `sprt_locked`) and the task label.
2. THE Report_Generator SHALL include in each Report the four section headings 「一、發生事項」, 「二、依據」, 「三、風險評估與建議」, and a fourth heading, in that order; the fourth heading SHALL be 「四、主管覆核清單」 for `demotion` Events and 「四、主管核准檢查清單」 for all other Supported_Event_Types.
3. THE Report_Generator SHALL state in section 「一、發生事項」 the task label, `level_before`, `level_after`, seq, and case id.
4. THE Report_Generator SHALL state in section 「二、依據」 the Statistic name and value against the Threshold, the Trigger_Case draft-versus-final differences, and the Window range with Window_Counts.
5. WHEN the Window contains one or more Cooldown_Rows, Capped_Rows, or Pending_Rows, THE Report_Generator SHALL state in section 「二、依據」 the number of Cooldown_Rows, Capped_Rows, and Pending_Rows and that those cases were not counted toward the Statistic.
6. WHEN the Event type is `promotion`, THE Report_Generator SHALL state in section 「三、風險評估與建議」 that the promotion takes effect after supervisor approval and that the L level needs re-assessment (「L 等級需重新評估」).
7. WHEN the Event type is `demotion`, THE Report_Generator SHALL state in section 「三、風險評估與建議」 that the demotion takes effect immediately, that auto-send is frozen, that the A2 auto-sent cases in the Window need review, and that the rule or prompt for each severe error category in the Counted_Window needs correction.
8. WHEN the Event type is `sprt_rejected`, THE Report_Generator SHALL state in section 「三、風險評估與建議」 that the task type stays at `level_after`, that Λ is reset to 0, that the next `Retest_Policy.cooldown` non-pending cases are not counted toward SPRT, that a retake starts from Λ = 0 after the cooldown, and the rejection count `retakes_used` against `Retest_Policy.max_retakes`.
9. WHEN the Event type is `sprt_locked`, THE Report_Generator SHALL state in section 「三、風險評估與建議」 that the task type is locked at `level_after` because the retakes are used up, that SPRT has stopped accumulating, that a manager review is required, and that a reset is allowed only after a major change (product terms, regulation, model, or prompt version).
10. THE Report_Generator SHALL include in the fourth section one item each for performance (Window_Counts), risk (severe cases and Statistic versus Threshold), Evaluator_Reliability, and Guardrail_State.
11. WHEN the Event type is `sprt_locked`, THE Report_Generator SHALL include in the fourth section an additional item for the manager review of the lock.
12. THE Report_Generator SHALL write each Report in Traditional Chinese, in an internal bank memo tone, as plain text without Markdown syntax (`#` headings, `**` emphasis, `|` tables, code fences) and without emoji.
13. THE Report_Generator SHALL write each section heading without a trailing full stop.
14. THE Report_Generator SHALL include in each Report a notice stating that the content is 合成資料 and that 示範銀行為虛構銀行.
15. THE Report_Generator SHALL separate the title line, section headings, and items of each Report with newline characters, so that the web page shows the Report string as-is with line breaks preserved.
16. WHERE the Fact_Sheet contains a Risk_Tier, THE Report_Generator SHALL state the Risk_Tier name of the task type in section 「二、依據」.
17. THE Report_Generator SHALL show every error category and severity in a Report by its Label_Map Chinese name instead of the English code; a category absent from the Label_Map is shown as stored, and an empty category is shown as 「未分類」.
18. THE Report_Generator SHALL state in the Evaluator_Reliability item that the metrics cover only cases with seq up to the Trigger_Row seq and use no data after the Event.

### Requirement 6: Model generation through Bedrock

**User Story:** As the 線 A developer, I want the model calls to respect the Bedrock rate limit and credential rules, so that the batch run stays within event constraints.

#### Acceptance Criteria

1. WHEN generating a Model_Report, THE Report_Generator SHALL call the Bedrock_Client `converse` API with a system prompt and the Fact_Sheet, and set only `maxTokens` in `inferenceConfig`.
2. THE Report_Generator SHALL instruct the model in the system prompt to use only the numbers in the Fact_Sheet and to follow the Report structure and style of Requirement 5.
3. THE Report_Generator SHALL create the Bedrock_Client with botocore automatic retries disabled.
4. THE Report_Generator SHALL start consecutive Bedrock_Client requests, including retries, at least 1.05 seconds apart.
5. IF a Bedrock_Client request fails with an error other than a Fatal_Error, THEN THE Report_Generator SHALL retry the request once.
6. IF a Bedrock_Client request fails with a Fatal_Error, THEN THE Report_Generator SHALL stop the run with a non-zero status and a message naming the error code, keeping the Reports already written.
7. THE Report_Generator SHALL obtain AWS credentials only through the default boto3 credential chain (environment variables or AWS CLI temporary credentials).
8. THE Report_Generator SHALL keep access keys, session tokens, Access Codes, and redemption codes out of source code, output files, and printed output.
9. WHILE the `--dry-run` option is set, THE Report_Generator SHALL build the Fact_Sheet and Template_Report for every Event with a Supported_Event_Type regardless of the skip rule, print the Template_Reports, the Unsupported_Event ids and types it skips, the stale Event ids it would remove, and the number of Template_Reports it would produce, and leave `data/reports.json` and `reports/reports_meta.json` unchanged, without creating a Bedrock_Client.
10. THE Report_Generator SHALL instruct the model in the system prompt to write numbers as Arabic digits copied from the Fact_Sheet, to name no autonomy level other than `level_before` and `level_after`, and to make no promotion, demotion, retake, or lock decision of its own.

### Requirement 7: Fact check, template fallback, and source recording

**User Story:** As an auditor, I want model-written reports verified against the computed facts and each report's origin recorded, so that a wrong or missing number never reaches the dashboard and the user can decide whether to loosen the checks.

#### Acceptance Criteria

1. WHEN a Model_Report is received, THE Report_Generator SHALL run the Fact_Check, which passes only when the Model_Report contains the formatted Statistic value, the formatted Threshold, the seq, the case id, `level_before`, `level_after`, the four section headings of Requirement 5 in order each on its own line without a trailing full stop, a first line holding the Event type label and the task label, and the synthetic-data notice.
2. THE Fact_Check SHALL fail a Model_Report that contains Markdown syntax listed in Requirement 5 or emoji.
3. THE Fact_Check SHALL fail a Model_Report that contains a number absent from the Fact_Sheet, where a number is a run of digits with an optional decimal part after Unicode NFKC normalization, and the allowed numbers are those appearing in the model prompt built from the Fact_Sheet or in the Template_Report for the Event.
4. THE Fact_Check SHALL fail a Model_Report that names an autonomy level `A0`, `A1`, `A2`, or `A3` other than the Event's `level_before` and `level_after`.
5. IF the Fact_Check fails, THEN THE Report_Generator SHALL store the Template_Report for the Event and record Report_Source `template` and the failed Fact_Check items as the Fallback_Reason in the Meta_File.
6. IF the Bedrock_Client request fails after one retry, THEN THE Report_Generator SHALL store the Template_Report for the Event and record Report_Source `template` and the error code and message as the Fallback_Reason in the Meta_File.
7. WHEN a Model_Report passes the Fact_Check, THE Report_Generator SHALL store the Model_Report and record Report_Source `model` and the model id in the Meta_File.
8. THE Report_Generator SHALL record in the Meta_File, for each Event, the Report_Source code (`model` or `template`), the Report_Source display label (「模型產生」 or 「模板備案」), the Fallback_Reason when the Report_Source is `template`, and the generation time.
9. THE Report_Generator SHALL build each Template_Report from the Fact_Sheet only, satisfying Requirement 5 and passing the Fact_Check.
10. THE Fact_Check SHALL fail a Model_Report that contains an English category or severity code from the Label_Map that does not appear in the Template_Report for the Event.
11. THE Report_Generator SHALL include the Label_Map in the model system prompt and instruct the model to use the Chinese names.

### Requirement 8: Fingerprints, skipping, and incremental writes

**User Story:** As the 線 A developer, I want reruns to skip unchanged events and replace stale ones, so that I spend Bedrock calls only where the timeline facts or engine rules changed, and a hash-chain update alone costs no Bedrock calls.

#### Acceptance Criteria

1. THE Report_Generator SHALL store the Fingerprint of each generated Report in the Meta_File under the Event id.
2. WHILE the `--force` option is not set, WHEN `data/reports.json` contains a Report for an Event id and the Meta_File Fingerprint for that id equals the Fingerprint of the current Event, THE Report_Generator SHALL skip the Event.
3. IF the Report or the Meta_File entry for an Event id is missing, or the stored Fingerprint differs from the current Event's Fingerprint, THEN THE Report_Generator SHALL regenerate the Report for that Event.
4. WHERE the `--force` option is set, THE Report_Generator SHALL regenerate the Reports for all Events with a Supported_Event_Type.
5. WHEN `data/reports.json` or the Meta_File contains an Event id that is absent from the current Timeline, THE Report_Generator SHALL remove that id from both files and print the removed id.
6. WHEN the Report for an Event is stored, THE Report_Generator SHALL write `data/reports.json` and the Meta_File before processing the next Event.
7. THE Report_Generator SHALL write `data/reports.json` and the Meta_File as UTF-8 with `ensure_ascii=False`, replacing each file through a temporary file so that an interrupted write leaves the previous file intact.
8. THE Report_Generator SHALL compute the Fingerprint from the fields listed in the Fingerprint definition only, excluding the Hash_Fields.
9. WHILE the `--force` option is not set, WHEN the only difference between the current Event and the Event that produced the stored Report is in the Hash_Fields, THE Report_Generator SHALL skip the Event without a Bedrock_Client call.

### Requirement 9: Automated tests

**User Story:** As the 線 A developer, I want offline tests that keep passing after a teammate changes thresholds and reruns the engine, so that I can verify behavior without AWS credentials, network access, or hard-coded data positions.

#### Acceptance Criteria

1. THE Test_Suite SHALL reside in `reports/test_generate_reports.py`, use `unittest`, and run with `python -m unittest reports.test_generate_reports` from the repository root without network access or AWS credentials.
2. THE Test_Suite SHALL replace the Bedrock_Client with a mock object in every test that exercises model generation.
3. THE Test_Suite SHALL compute every expected value either from the data under test at test time (Synthetic_Fixture inputs, or `data/cases.json`, `data/timeline.json`, and the Engine_Config when the real data is used) or check structure and rules only, with no literal event id, seq, case id, case count, or statistic value of the real data in any assertion.
4. THE Test_Suite SHALL use Synthetic_Fixtures in temporary directories for behavior tests of fallback, fatal errors, skipping, regeneration, stale removal, Unsupported_Event handling, Meta_File contents, and Run_Summary output, and SHALL leave `data/reports.json` and `reports/reports_meta.json` unchanged.
5. THE Test_Suite SHALL verify, for every SPRT_Event in the real data and in the Synthetic_Fixtures, that the sum of `gate_for(level_before).llr` over the Counted_Window cases equals the Trigger_Row `sprt_lambda` within 0.0001.
6. THE Test_Suite SHALL verify, for every `demotion` Event in the real data and in the Synthetic_Fixtures, that the CUSUM recursion `max(0, S + cusum.llr)` over the Counted_Window cases, starting from 0, ends at the Trigger_Row `cusum_s` within 0.0001.
7. THE Test_Suite SHALL verify Threshold selection for each Supported_Event_Type against values computed from the Engine_Config.
8. THE Test_Suite SHALL verify, with a Synthetic_Fixture whose `EngineConfig` produces an `sprt_rejected` Event followed by Cooldown_Rows, that no Window of a later Event of that task type contains those Cooldown_Rows in its Counted_Window and that the reported Cooldown_Rows count equals the number of Window rows with `sprt_status` `cooldown`.
9. THE Test_Suite SHALL verify, with a Synthetic_Fixture whose `EngineConfig` produces a `sprt_locked` Event, that a Report is produced with the 【鎖定報告】 label, the lower SPRT Threshold, the section 「三、風險評估與建議」 statements of Requirement 5 criterion 9, and the manager review checklist item.
10. THE Test_Suite SHALL verify Evaluator_Reliability counts against an independent count of AI_Evaluated_Cases from the data under test, and SHALL verify that a Synthetic_Fixture with no AI_Evaluated_Cases yields the unavailable statement.
11. THE Test_Suite SHALL verify that a Model_Report missing a required fact or containing a number absent from the Fact_Sheet, or a Bedrock failure after one retry, results in a stored Template_Report with Report_Source `template` and a non-empty Fallback_Reason in the Meta_File.
12. THE Test_Suite SHALL verify that a Fatal_Error stops the run and keeps previously written Reports.
13. THE Test_Suite SHALL verify the skip rule, regeneration on Fingerprint mismatch (including a change of `cooldown_left`, `retakes_used`, or `event.note` alone), `--force` regeneration, and removal of stale Event ids.
14. THE Test_Suite SHALL verify that request start times, including retries, are at least 1.05 seconds apart, using a mocked clock.
15. THE Test_Suite SHALL verify that every Template_Report for the real data and for the Synthetic_Fixtures passes the Fact_Check.
16. THE Test_Suite SHALL verify that the Run_Summary totals equal counts computed from the Meta_File and `data/reports.json` written by the test run.
17. THE Test_Suite SHALL verify that changing only the Hash_Fields of an Event leaves the Event's Fingerprint unchanged, and that a rerun after that change skips the Event with zero Bedrock_Client calls and leaves the stored Report unchanged.
18. THE Test_Suite SHALL verify, with a Synthetic_Fixture whose Timeline contains a `reset` Event (produced through the `resets` argument of `engine.run.process`) and an Event with an arbitrary unknown `event.type`, that the run finishes with a zero exit status, prints each skipped Event id with its type, stores no Report for those Events, and excludes those Events from the stale-removal count.
19. THE Test_Suite SHALL verify that a run leaves the Demo_Reset_Timeline unread, by checking that no Report key in the run output starts with `D`, or by asserting that the Report_Generator opens no path equal to `data/demo_reset_timeline.json`.
20. THE Test_Suite SHALL verify, with a Synthetic_Fixture whose `EngineConfig.max_level` caps a task type below A2 so that Capped_Rows occur, that the Capped_Rows are excluded from the Counted_Window and that the reported Capped_Rows count equals the number of Window rows with `sprt_status` `capped`.
21. THE Test_Suite SHALL verify that every value in `data/reports.json` written by a test run is a string and that every Template_Report contains newline characters between its title line and section headings.
22. THE Test_Suite SHALL verify that no Template_Report contains a Label_Map English code, that each listed severe case shows its Label_Map name, that the system prompt contains every Label_Map entry, and that the Fact_Check fails a Model_Report containing a Label_Map code.
23. THE Test_Suite SHALL verify that changing the AI judgements of cases with seq greater than the Trigger_Row seq leaves the Evaluator_Reliability of the Event unchanged.
24. THE Test_Suite SHALL verify that a `demotion` Report uses the heading 「四、主管覆核清單」 and that every other Report uses 「四、主管核准檢查清單」.

### Requirement 10: Run summary

**User Story:** As the 線 A developer, I want the run to tell me how many reports came from the model and how many fell back to the template and why, so that I can decide whether to loosen the fact check.

#### Acceptance Criteria

1. WHEN a run without `--dry-run` finishes or stops on a Fatal_Error, THE Report_Generator SHALL print a Run_Summary.
2. THE Run_Summary SHALL state, over all Event ids in `data/reports.json` after the run (including Events skipped in this run, with Report_Source read from the Meta_File), the number of Reports with Report_Source `model` and the number with Report_Source `template`.
3. THE Run_Summary SHALL list, for each Report in `data/reports.json` with Report_Source `template`, the Event id and the Fallback_Reason.
4. THE Run_Summary SHALL state separately, for this run only, the number of Reports newly stored with Report_Source `model`, the number newly stored with Report_Source `template`, the number of Events skipped by the Fingerprint rule, the number of stale Event ids removed, and the number of Unsupported_Events skipped.
5. IF a Report in `data/reports.json` has no Report_Source in the Meta_File, THEN THE Run_Summary SHALL count the Report as source unknown and list the Event id.

### Requirement 11: Shared dependency file

**User Story:** As the 線 A developer, I want `boto3` listed in the shared dependency file, so that teammates can install what `evaluator/evaluate.py` and the Report_Generator need.

#### Acceptance Criteria

1. THE 線 A developer SHALL add one line `boto3>=1.35` to `requirements.txt` and keep the existing lines of `requirements.txt` unchanged.

### Requirement 12: Steering file update

**User Story:** As the 線 A developer, I want the product steering to match the current engine rules and Demo scope, so that Kiro and teammates work from the same rules.

#### Acceptance Criteria

1. THE 線 A developer SHALL replace rule 3 of section 「七、v4 補充規則」 in the Steering_File with text stating: 判不合格 → 留在原等級、Λ 歸零，接下來冷卻 50 件（pending 不算）不計入 SPRT，之後 Λ 從 0 重考；每個等級最多重考 2 次，第 3 次判不合格產生 `sprt_locked` 事件、鎖定在該等級、SPRT 停止累積、需主管覆核（重大變更後才可重置）.
2. THE 線 A developer SHALL state in section 6.1 of the Steering_File that both gates (A0→A1 and A1→A2) use the `strict` preset with p1 = 2%, p0 = 10%, α = β = 5%, and that the old `handoff` preset (5%/25% for A0→A1) is not adopted.
3. THE 線 A developer SHALL replace 「Λ 歸零；之後 31 件無錯，不會升到 A2」 in the 爭議款類 line of section 「八、Demo 範圍」 with text stating that after the rejection at dispute case 39 the task type enters a 50-case cooldown, that the remaining 31 dispute cases are all within the cooldown so no retake happens, and that the task type ends at A1.
4. THE 線 A developer SHALL add to the 「做」 column of the table in section 「八、Demo 範圍」 of the Steering_File, as new table rows or as bullets directly below the table, these three items: 稽核紀錄 hash chain（每個事件有 prev_hash / hash，可驗證是否被竄改；`python -m engine.audit_chain`）; 鎖定 → 主管覆核 → 重置示範線（`data/demo_reset_timeline.json`，事件編號 D01–D06，獨立於主線 E01–E05）; ROI 效益試算（只算工時、參數為假設值、不換算金額）.
5. THE 線 A developer SHALL keep all existing rows of the section 「八、Demo 範圍」 table and all other content of the Steering_File unchanged, apart from the edits in criteria 1–4.

### Requirement 13: Evaluator comparison source

**User Story:** As the 線 A developer, I want the evaluator's final comparison to use the answer key, so that it compares the AI result with `seeded_severity` instead of with itself.

#### Acceptance Criteria

1. THE Evaluator_Script `report` function SHALL use each case's `seeded_severity` from `data/cases.json` as the expected severity.
2. THE 線 A developer SHALL update the line of the Evaluator_Script module docstring that describes the comparison against the `eval` 標準答案 so that it names `seeded_severity` as the answer key.
3. THE 線 A developer SHALL keep all other behavior and code of the Evaluator_Script unchanged.

### Requirement 14: Model output limit and diagnostics

**User Story:** As the 線 A developer, I want the output limit to leave room for the model's reasoning, and a way to inspect one raw model response or regenerate only selected events, so that I can diagnose template fallbacks without overwriting the other reports.

Background (12/3): the model returns a `reasoningContent` block before the report text, and its reasoning tokens count toward `maxTokens`. With `maxTokens` 1500, two reports came back without usable text and fell back to the template; after raising the limit they passed, and the longer one used 1637 output tokens.

#### Acceptance Criteria

1. THE Report_Generator SHALL set `maxTokens` to 4000.
2. THE Report_Generator SHALL build the Model_Report from the `text` content blocks of the response only, ignoring `reasoningContent` blocks.
3. IF a Bedrock_Client response has `stopReason` `max_tokens`, THEN THE Report_Generator SHALL treat the request as failed and retry once under Requirement 6; IF the retry also fails, THEN it SHALL store the Template_Report with a Fallback_Reason naming the limit, the output token count, and the text length.
4. THE Report_Generator SHALL record in the Meta_File, for each Event generated through the Bedrock_Client, the `stopReason`, the input and output token counts, the content block types, and the text length, and SHALL append these values to the Fallback_Reason when the Fact_Check fails.
5. WHERE the `--debug-event <event id>` option is set, THE Report_Generator SHALL call the Bedrock_Client once, without retry, for that Event, print every content block, the `stopReason`, the token counts, the elapsed time, and the Fact_Check result, and leave `data/reports.json` and the Meta_File unchanged.
6. IF the `--debug-event` id is not an Event with a Supported_Event_Type, THEN THE Report_Generator SHALL print that the Event was not found and exit with a non-zero status.
7. WHERE the `--only <event ids>` option is set with comma-separated ids, THE Report_Generator SHALL regenerate the listed Events regardless of the Fingerprint, leave every other Event's Report and Meta_File entry unchanged, skip stale-id and Unsupported_Event cleanup, print a warning for each listed id that is not an Event with a Supported_Event_Type, and state the number of unselected Events in the Run_Summary.
8. THE Test_Suite SHALL verify criteria 2, 3, 4, 5, and 7 with mocked Bedrock_Clients and Synthetic_Fixtures.
