# DataPlumber: End-to-End Workflow

This document explains the full user workflow of DataPlumber for demos and presentations.

## 1) What the app does

DataPlumber lets teams:

- Connect data sources (CSV, PostgreSQL, MySQL, BigQuery)
- Build a semantic knowledge base (KB) from selected tables
- Validate NL-to-SQL behavior using generated test cases
- Ask business questions in natural language
- Pin chartable answers to reusable dashboards
- Persist everything (connections, KBs, schemas, dashboards, history)

---

## 2) Login and access

- User opens the app and sees a login screen.
- Fixed credentials (demo mode):
  - Username: `asgebi`
  - Password: `password123`
- No signup flow.
- Session is stored in browser local storage and can be logged out from sidebar.

---

## 3) Connection setup (Databases / CSV)

### 3.1 Create a connection

User can create:

- CSV upload source
- PostgreSQL source
- MySQL source
- BigQuery source

Connection can be given a custom display name.

### 3.2 Optional enum JSON upload (DB sources)

- User can upload enum reference JSON during DB connection setup.
- During KB generation, these enum mappings are matched to columns (deterministic + AI-assisted match).
- This helps convert coded values into readable labels in queries/charts.

### 3.3 Persistence

- Connection definitions and metadata are saved to app persistence storage.
- Connection testing endpoint provides actionable hints on failure.

---

## 4) Knowledge Base workflow

Each connection can have multiple Knowledge Bases.

### 4.1 Select/Create KB

- User can create, rename, delete KBs under the same connection.
- Each KB has independent:
  - selected tables
  - draft/saved semantic YAML
  - generation instructions
  - validation state

### 4.2 Table selection

- Full-screen table selector with grouping/search.
- User picks only relevant tables for that KB.
- Selection is persisted per KB.

### 4.3 Optional generation instructions

User can add domain rules such as:

- soft-delete semantics (e.g., non-empty `deleted` means deleted)
- business joins/derivations (e.g., site/domain from `lite_sites`)

These instructions are now used in:

- schema generation
- ask query planning
- validation query planning
- validation auto-repair rounds

### 4.4 Generate semantic layer

- Draft generation runs in chunks (for large schemas).
- Progress is shown with percentage and status.
- Auto-recovery handles polling/job interruptions.
- YAML parsing is hardened against malformed model output.

### 4.5 Save semantic definitions

- User can review/edit YAML and save.
- Draft and saved YAML are both persisted.

---

## 5) Validation workflow (Run Test Cases)

### 5.1 Generate validation suite

System auto-builds NL test cases from schema patterns, including:

- counts, totals, averages, breakdowns
- trends/time-series
- categorical summaries

### 5.2 Execute and monitor

- Validation runs asynchronously as a job.
- UI shows:
  - real-time pass/fail counts
  - auto-fixed count
  - current case name
  - progress percentage

### 5.3 Auto-repair loop

If cases fail:

- system can refine semantic YAML using failure feedback
- re-run tests for configured repair rounds
- store final repaired YAML + validation outputs

### 5.4 Persistence

Validation results and status are persisted per KB.

---

## 6) Ask workflow (NL Q&A)

### 6.1 KB-first question flow

- User selects a Knowledge Base (not raw DB).
- Ask endpoint uses selected KB semantic context.

### 6.2 Query planning and execution

For each question:

1. Build semantic context from YAML
2. Include KB generation instructions as business rules
3. LLM generates SQL plan
4. Execute SQL on source
5. Return:
   - SQL query
   - metrics table
   - analysis text
   - chart data (if chartable)

### 6.3 Enum handling

- Enum mappings are enforced in query/result processing.
- Label columns are auto-added when needed.
- UI shows `Enum labels resolved` badge when applied.

### 6.4 Suggestion quality

Ask suggestions are pulled from validation results but filtered to be meaningful:

- keeps quantifiable business prompts
- suppresses low-value technical prompts (e.g., averages on `_id` fields)

---

## 7) Dashboard workflow

### 7.1 Create and manage dashboards

- Multiple dashboards supported.
- Widgets are pinned from Ask results.
- Each widget retains:
  - question
  - query
  - chart type
  - metrics snapshot
  - KB link

### 7.2 Refresh and control

- Dashboard-level reload refreshes all widgets.
- Widget-level reload refreshes one widget.
- Shows relative "last refreshed" timing.

### 7.3 Layout and styling

- Resizable widgets (small/medium/large)
- Drag/reorder widgets
- Collapsible dashboard selector panel
- Professional theme selector with multiple options

### 7.4 Persistence

Dashboards and widgets are persisted across restarts.

---

## 8) History and Settings

### 8.1 History

- Ask interactions (question/query/analysis/results metadata) are stored.
- User can resume context from history.

### 8.2 Settings

- App-level profile/config controls are available.

---

## 9) Reliability and resilience highlights

- Atomic persistence writes and recovery for corrupted state
- Hardened JSON serialization for NaN/Inf/Decimal/Timestamp
- Robust YAML sanitization + parse fallbacks
- Validation exception handling with deterministic SQL fallback
- Chunked generation resume/retry support

---

## 10) 4-minute demo flow (recommended)

Use this sequence for presentation:

1. **Login** (`asgebi` / `password123`)
2. **Connections**: open an existing DB/CSV connection (mention enum JSON support)
3. **Knowledge Base**:
   - choose KB
   - show selected tables
   - show optional generation instructions
   - show generated semantic YAML
4. **Run Validation**:
   - show live progress + current case + pass/fail chips
   - mention auto-repair loop and persistence
5. **Ask**:
   - run one business question
   - show SQL + metrics + chart + analysis
   - show enum label resolution badge (if applicable)
6. **Dashboards**:
   - pin result
   - switch chart style
   - refresh widget
   - change theme

Closing message:

> "DataPlumber converts raw schema into business-ready analytics with a KB-first loop: define, validate, ask, and operationalize insights in dashboards."

---

## 11) Backup talking points (Q&A)

- **How does it avoid hallucination?**
  - Semantic layer + table selection + validation loop + SQL execution feedback.
- **How does it scale to large schemas?**
  - Chunked generation with progress, retries, and merge parsing hardening.
- **What persists?**
  - Connections, KBs, selected tables, YAML drafts/saved versions, validation state, dashboards, widgets, history.
- **How are enums resolved?**
  - Uploaded enum references + schema inference + query/result post-processing.

