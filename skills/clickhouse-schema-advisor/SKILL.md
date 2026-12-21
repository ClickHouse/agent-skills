---
name: clickhouse-schema-advisor
description: "Use when a user wants to run ClickHouse Cloud Schema Advisor through the Cloud API — listing schema recommendations, generating a schema change plan, running impact analysis (source or ephemeral), promoting a full table rebuild, applying or rolling back finalization SQL, materializing indexes/projections, or cleaning up sandbox tables. Before starting, verify prerequisites: Schema Advisor private preview access, organization AI features enabled, and a ClickHouse Cloud API key with view-schema-advisor / manage-schema-advisor permissions (plus create-service and manage-backups for ephemeral impact analysis)."
license: Apache-2.0
metadata:
  author: ClickHouse Inc
  version: "0.1.0"
---

# ClickHouse Cloud Schema Advisor (API Workflow)

Drive ClickHouse Cloud Schema Advisor end-to-end through the Cloud API: inspect recommendations, generate a plan, optionally benchmark it with impact analysis, deploy it (`cutover` full table rebuild or `in_place` `ALTER TABLE`), materialize new indexes/projections, and clean up sandbox tables.

Schema Advisor is in **private preview** and these endpoints are in beta. The workflow never advances on its own — nothing touches the production table until `apply` is explicitly called.

Full published guide (agent-friendly Markdown):
`https://clickhouse.com/docs/products/cloud/features/ai-ml/schema-advisor-api.md`

---

## Mandatory Safety Guardrails

Follow these rules on every run:

1. **Never call `apply`, `cleanup`, or `dismiss` without explicit user confirmation.**
   - Before `apply`: show `sourceTable`, `mode` (`cutover` vs `in_place`), the exact `applySql`, and impact analysis `summaries` (if run).
   - Before `cleanup`: show `cleanupSql` and warn that for `cutover` (full table rebuild) plans, cleanup drops the sandbox tables and **permanently removes the ability to roll back**.
   - Before `dismiss` (on a plan or recommendation): confirm the user wants to abandon it (dismissing a plan also drops any sandbox tables it created).
2. **Never call `approve` on `plan_waiting_for_approval` without showing `unresolvedIssues` to the user first.** Make it clear to the user that a `critical` issue means Schema Advisor's review agent thinks the change is **not safe** for this table.
3. **Never ask the user to paste API keys into chat.** Expect `KEY_ID`, `KEY_SECRET`, `ORG_ID`, and `SERVICE_ID` to be exported in the shell environment (or loaded from a local `0600` env file).
4. **Keep the user informed while long-running steps execute.** Poll plan generation, impact analysis, promotion, and materialization and report status updates to the user as they progress.
5. **Respect ClickHouse Cloud OpenAPI rate limits.** Never poll faster than every 5 seconds; use a longer interval (15–30 seconds) for slow provisioning or bulk-copy states (`creating_ephemeral_service`, `materializing_data`, promotion, materialization) so a long run stays well under the limits. Avoid redundant calls, and if you receive `429`, wait for the number of seconds in the `Retry-After` header before retrying.
6. **Bound every poll loop with a wall-clock deadline and never silently give up.** Ephemeral impact analysis, promotion, and materialization can each take hours on large tables — the per-operation deadlines below are safe upper bounds, not expected durations. If a deadline passes before a terminal status, report the last observed `status` to the user and let them decide whether to keep polling or cancel the operation.

---

## Prerequisites & Authentication

Before making calls, verify the user has:

- **Schema Advisor access** enabled for their organization (private preview).
- **AI features enabled** for their organization (endpoints return `403` if disabled).
- **An API key** in the same organization as the target service, with:

| Calls | Required Permission |
| --- | --- |
| `GET` | `control-plane:service:view-schema-advisor` |
| `POST` and `PATCH` | `control-plane:service:manage-schema-advisor` |
| `ephemeral` impact analysis (additional) | `control-plane:organization:create-service` and `control-plane:service:manage-backups` |

- **IP allow list**: if the key has an IP allow list, the caller's IP must be on it (`403` otherwise).

All requests use **HTTP Basic auth** with the exported `KEY_ID` and `KEY_SECRET` against:

```bash
export SA="https://api.clickhouse.cloud/v1/organizations/$ORG_ID/services/$SERVICE_ID/schemaAdvisor"
# Resolve SA_CLIENT to this installed skill’s scripts/sa_http.py.
sa_request() { python3 "$SA_CLIENT" request "$@"; }
# Create one directory per operation; retain its exact path across tool calls.
SA_STATE_DIR=$(mktemp -d)
```

Responses wrap data in `{"result": ...}` (or `{"error": ..., "issues": [...]}` on failure). Keep `requestId` from any failing response for support.

### Response handling and operation identity

Use [scripts/sa_http.py](scripts/sa_http.py) for shell requests. Set `SA_CLIENT` to that file's actual installed path. It requires Python 3; the examples also use `jq`. When an API tool or test adapter replaces this transport, apply the same rules to its structured status, headers, and body.

- **IDs are opaque values, not names to reconstruct.** After successful creation, save the response and extract the exact `result.planId` or `result.benchmarkId` programmatically. Never derive a benchmark ID from a plan ID, table name, scenario name, or a previous run. Before each request, use the captured value rather than retyping it from memory.
- Keep each plan/benchmark response with its organization, service, and parent-plan scope. The helper's `id` command rejects responses from another service/operation and missing, empty, or `null` IDs. If state is lost, recover through the list endpoint and identify the intended resource; do not guess or start a duplicate operation.
- A successful process exit is not proof of HTTP success. Check HTTP status first, then require a valid result envelope, then inspect the async operation's status. Never extract IDs or SQL from an error response. Every example must stop on a nonzero helper exit.
- Report errors with HTTP status, `code`, `error`, `issues`, and `requestId` when available. For a failed benchmark start, explicitly state that no benchmark ID was obtained and stop; do not enter a poll loop with an empty ID or silently switch to the source service.
- The helper retries only **GET** requests, at most three attempts within a 120-second budget. It honors `Retry-After` (seconds or HTTP date) for 429/503 and stops if the required wait exceeds the budget. Other read errors stop immediately, except transient transport/502/504 errors. Keep operation-level polling deadlines separate from this request-level budget.
- Never automatically retry a POST/PATCH after a transport error, timeout, malformed success response, or 5xx. The write may have committed. Inspect the current resource/list before deciding what to do. In particular, repeating cutover `apply` can undo a successful deployment. A rejected 429 write must also be reported with `Retry-After`; wait and establish that retrying the unchanged operation is appropriate before resubmitting.
- On a 404, compare the requested path against the saved response and service scope. Correct a transcription error from the saved value; do not fabricate another ID.


---

## Sequential Call Order

```plaintext
# 1. Start a plan (202 -> save result.planId)
GET   $SA/recommendations[?tableName=<table>]
POST  $SA/recommendations/{recommendationId}/plans
POST  $SA/plans                                      {"prompt","table","database"}

# 2. Poll plan until ready, plan_waiting_for_approval, or terminal state
GET   $SA/plans/{planId}

# 3. Only if status is plan_waiting_for_approval (confirm with user first)
PATCH $SA/plans/{planId}/status                      {"command":"approve"|"dismiss"}

# 4. Optional impact analysis (202 -> save result.benchmarkId; poll until completed)
POST  $SA/plans/{planId}/benchmarks                  {"target":"source"|"ephemeral"}
GET   $SA/plans/{planId}/benchmarks/{benchmarkId}
GET   $SA/plans/{planId}/benchmarks

# 5. Inspect finalization (check mode, availability, sourceTable, applySql)
GET   $SA/plans/{planId}/finalization

# 6. Full table rebuild (mode == "cutover") only; skip for "in_place"
POST  $SA/plans/{planId}/promotion                   {"candidate":"auto","verification":"rowCount"}
GET   $SA/plans/{planId}/promotion

# 7. Apply (GET latest applySql, confirm with user, send exact expectedSql)
GET   $SA/plans/{planId}/finalization
PATCH $SA/plans/{planId}/finalization/status         {"command":"apply","expectedSql":"<applySql>"}

# 8. Only for in_place plans adding an index or projection (poll materialization.status)
PATCH $SA/plans/{planId}/finalization/status         {"command":"materialize","expectedSql":"<materializeSql>"}
GET   $SA/plans/{planId}/finalization

# 9. Cleanup after verifying the new schema in production (confirm with user first)
PATCH $SA/plans/{planId}/finalization/status         {"command":"cleanup","expectedSql":"<cleanupSql>"}
```

If you lose a `planId`, list the service's plans (newest first, paginated with `cursor` and `limit`) via `GET $SA/plans`.

---

## Step-by-Step Workflow

### Step 1: Start a Plan

Before starting, **ask the user** whether they already have a specific schema change in mind (prompt) or if they would like ClickHouse Schema Advisor to suggest recommendations for their service/table.

**Option A — From a recommendation:**

List active recommendations (`tableName` is optional; pages of up to 100 using `nextCursor` as `cursor`):

```bash
sa_request GET /recommendations || exit 1
# Narrow to one exact table name:
sa_request GET '/recommendations?tableName=sales_analysis' || exit 1
```

Generate a plan from a chosen `RECOMMENDATION_ID`:

```bash
sa_request POST "/recommendations/$RECOMMENDATION_ID/plans" \
  --save "$SA_STATE_DIR/plan.json" || exit 1
PLAN_ID=$(python3 "$SA_CLIENT" id "$SA_STATE_DIR/plan.json" planId \
  --from-path "/recommendations/$RECOMMENDATION_ID/plans") || exit 1
```

To dismiss an unwanted recommendation (only after user confirmation):
`PATCH $SA/recommendations/$RECOMMENDATION_ID/status` with `{"command":"dismiss"}`.

**Option B — From a prompt:**

`prompt` and `table` are required; `database` defaults to `default`:

```bash
sa_request POST /plans \
  --data '{"database":"default","table":"sales_analysis","prompt":"Change the primary key to match the filters we run most often"}' \
  --save "$SA_STATE_DIR/plan.json" || exit 1
PLAN_ID=$(python3 "$SA_CLIENT" id "$SA_STATE_DIR/plan.json" planId \
  --from-path /plans) || exit 1
```

Both return `202` with `result.planId`. The examples persist that response and extract `PLAN_ID`; stop if either step fails. Reuse the captured ID, not an inferred identifier.

---

### Step 2: Poll the Plan

Poll while `status` is `planning` (10-minute wall-clock deadline, at least 5s apart) and give the user brief progress updates while it runs. Stop immediately on `ready`, `plan_waiting_for_approval`, `plan_failed`, `cancelled`, `dismissed`, or any HTTP/transport error or missing status:

```bash
DEADLINE=$(( $(date +%s) + 600 ))
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
  BODY=$(sa_request GET "/plans/$PLAN_ID") || exit 1
  STATUS=$(printf '%s' "$BODY" | jq -r '.result.status // empty')
  echo "${STATUS:-NO_STATUS}"
  case "$STATUS" in
    planning)
      sleep 5
      ;;
    ready|plan_waiting_for_approval|plan_failed|cancelled|dismissed)
      printf '%s\n' "$BODY" | jq '.result | {status, title, errorMessage, errorCode, unresolvedIssues, support}'
      break
      ;;
    *)
      printf '%s\n' "$BODY"
      break
      ;;
  esac
done
```

If the deadline expires, report `PLAN_ID`, the last status and that generation is still pending; ask whether to resume polling. A timeout is not readiness.

Inspect `recommendedSchema` and `support`: if `support` reports `false` for benchmarking or deploying, surface `reasons` to the user before continuing.

---

### Step 3: Approve or Dismiss (Only if `plan_waiting_for_approval`)

Show `unresolvedIssues` (each has `severity`: `critical`, `warning`, or `info`) to the user and ask how to proceed. Explicitly tell the user that `critical` means the review agent thinks the change is **not safe** for this table.

```bash
# Choose ONE action, only after the corresponding user confirmation.
sa_request PATCH "/plans/$PLAN_ID/status" --data '{"command":"approve"}' || exit 1
# Dismiss instead only if the user explicitly chooses to abandon the plan:
# sa_request PATCH "/plans/$PLAN_ID/status" --data '{"command":"dismiss"}' || exit 1
```

---

### Step 4: Impact Analysis (Strongly Recommended)

**Strongly recommend running impact analysis before deploying.** Although it is technically optional, it replays the service's most frequent queries against a sample of both the original and recommended schemas so the user can verify latency, rows/bytes read, and result equivalence before anything touches production.

Choose where the benchmark runs with `target`:

- `"target":"ephemeral"` — restores a temporary service from the latest backup so production is not loaded.
- `"target":"source"` — runs directly on the target service (no extra permissions or backups needed).

**Limitations of `ephemeral` services** (explain these to the user if `ephemeral` fails or cannot be started, and offer `"target":"source"` as an alternative):
- **Requires an existing backup:** The target service must have at least one completed backup to restore from.
- **Requires elevated API key permissions:** Needs `control-plane:organization:create-service` on the organization and `control-plane:service:manage-backups` on the service (in addition to `manage-schema-advisor`). Organization Admin has all three; a Service Admin-only key cannot create services and will get a `403`.
- **Longer startup time:** Provisioning and restoring the temporary service (`creating_ephemeral_service`) adds latency before query replay begins.
- **Organization limits:** Can fail if the organization has reached its service quota or cannot provision a temporary service in the same region/tier.

```bash
sa_request POST "/plans/$PLAN_ID/benchmarks" \
  --data '{"target":"ephemeral"}' --save "$SA_STATE_DIR/benchmark.json" || exit 1
BENCHMARK_ID=$(python3 "$SA_CLIENT" id "$SA_STATE_DIR/benchmark.json" benchmarkId \
  --from-path "/plans/$PLAN_ID/benchmarks") || exit 1
# Reuse this exact returned value for every benchmark GET/PATCH.
```

Poll until `completed`, `failed`, or `cancelled` (stop on any error), and report status transitions (`creating_ephemeral_service`, `extracting_workload`, `materializing_data`, `tables_ready`, `running`) to the user so they know what is happening.

Use a wall-clock deadline rather than a fixed attempt count: `ephemeral` runs provision and restore a temporary service (`creating_ephemeral_service`) and then materialize the sample data (`materializing_data`) before query replay begins, and either of those can take tens of minutes on their own — far longer than the active `running` phase. Keep every `sleep` at or above the 5-second minimum and use a longer interval during the slow provisioning/restore states so the poll loop stays comfortably under rate limits over long runs:

```bash
# 2 hour deadline — safe cap for ephemeral provisioning + restore + replay.
# `source` runs almost always finish in a fraction of this but share the cap.
DEADLINE=$(( $(date +%s) + 7200 ))
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
  [ -n "$BENCHMARK_ID" ] || { echo "Missing captured benchmark ID; stop and recover the response" >&2; exit 1; }
  BODY=$(sa_request GET "/plans/$PLAN_ID/benchmarks/$BENCHMARK_ID") || exit 1
  STATUS=$(printf '%s' "$BODY" | jq -r '.result.status // empty')
  echo "${STATUS:-NO_STATUS}"
  case "$STATUS" in
    creating_ephemeral_service|materializing_data)
      # Long provisioning / bulk-restore states — poll less often.
      sleep 30
      ;;
    queued|extracting_workload|tables_ready|running)
      sleep 10
      ;;
    completed|failed|cancelled)
      break
      ;;
    *)
      printf '%s\n' "$BODY"
      break
      ;;
  esac
done
```

- If the deadline is reached before a terminal status, tell the user the last observed `status` and offer to either keep polling or cancel the benchmark (`PATCH $SA/plans/$PLAN_ID/benchmarks/$BENCHMARK_ID/status` with `{"command":"cancel"}`) — never silently abandon a running benchmark.
- When `completed`, present `summaries` (latency, rows read, bytes read, result equivalence) to the user.
- To list past runs for a plan: `GET $SA/plans/$PLAN_ID/benchmarks` (paginated with `cursor`/`limit`).
- You can start a new run after `failed` or `cancelled`, but not after `completed`.

---

### Step 5: Check Finalization & Promote (`cutover` Only)

Fetch finalization first:

```bash
FINAL=$(sa_request GET "/plans/$PLAN_ID/finalization") || exit 1
printf '%s\n' "$FINAL" | jq '.result | {mode, status, availability, sourceTable, applySql}'
```

- **`mode == "cutover"` (full table rebuild):** Run promotion before `apply`. Promotion copies data into a new table without changing the live table.
  - `candidate`: `"auto"` (default, reuses benchmark table if compatible), `"reuseBenchmark"`, or `"create"`.
  - `verification`: `"rowCount"` (faster) or `"checksum"` (scans both tables).
- **`mode == "in_place"` (`ALTER TABLE`):** Skip promotion (`POST .../promotion` fails with `PROMOTION_NOT_APPLICABLE`).

```bash
sa_request POST "/plans/$PLAN_ID/promotion" \
  --data '{"candidate":"auto","verification":"rowCount"}' || exit 1
```

`202` means promotion started; `200` means a promotion is already running. Poll `GET $SA/plans/$PLAN_ID/promotion` and share progress updates with the user until `status` is `completed` (check `verification.result == "matched"`), `failed`, or `cancelled`. Promotion copies the full source table into the sandbox, so on large tables this can take hours — use a generous wall-clock deadline and never poll faster than every 5 seconds:

```bash
# 4 hour deadline — safe cap for a full-table copy of a large source table.
DEADLINE=$(( $(date +%s) + 14400 ))
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
  BODY=$(sa_request GET "/plans/$PLAN_ID/promotion") || exit 1
  STATUS=$(printf '%s' "$BODY" | jq -r '.result.status // empty')
  echo "${STATUS:-NO_STATUS}"
  case "$STATUS" in
    queued|running|verifying)
      sleep 15
      ;;
    completed|failed|cancelled)
      printf '%s\n' "$BODY" | jq '.result | {status, verification, errorMessage, errorCode}'
      break
      ;;
    *)
      printf '%s\n' "$BODY"
      break
      ;;
  esac
done
```

If the deadline is reached before a terminal status, report the last observed `status` and offer to keep polling or cancel the promotion via `PATCH $SA/plans/$PLAN_ID/promotion/status` with `{"command":"cancel"}`.

---

### Step 6: Apply the Change

1. Fetch the latest finalization (`GET $SA/plans/$PLAN_ID/finalization`).
2. Verify `availability.apply.allowed` is `true` (if `false`, report `availability.apply.reason`).
3. **Show `sourceTable`, `mode`, and `applySql` to the user and get explicit confirmation.**
4. Send the exact `applySql` back as `expectedSql`:

```bash
# Phase A: read and show the change, then stop for user confirmation.
sa_request GET "/plans/$PLAN_ID/finalization" --save "$SA_STATE_DIR/finalization.json" || exit 1
jq -e '.body.result.availability.apply.allowed == true' "$SA_STATE_DIR/finalization.json" >/dev/null || exit 1
jq '.body.result | {sourceTable, mode, applySql}' "$SA_STATE_DIR/finalization.json"
```

After the user approves that exact SQL, execute separately using the same snapshot. Do not re-fetch and silently substitute different SQL between approval and submission:

```bash
PAYLOAD=$(jq -e '.body.result.applySql | select(type == "string" and length > 0) | {command:"apply",expectedSql:.}' "$SA_STATE_DIR/finalization.json") || exit 1
sa_request PATCH "/plans/$PLAN_ID/finalization/status" --data "$PAYLOAD" || exit 1
```

- A transport error or 5xx leaves the outcome uncertain: read finalization before considering a retry. Never repeat `apply` merely because its response was lost.
- If this returns `409` with `code: "FINALIZATION_SQL_CHANGED"`, re-fetch `GET .../finalization`, show the updated `applySql`, and get fresh user confirmation before retrying. Do not claim an earlier benchmark validates revised SQL unless the plan/benchmark association proves it.
- **Rollback (`cutover` only, before cleanup):** Re-fetch `GET .../finalization` (the `applySql` changes after the first swap), confirm with the user, and call `apply` again with the new `expectedSql`.

---

### Step 7: Materialize Existing Data (`in_place` Indexes/Projections Only)

For `in_place` plans that add an index or projection, `apply` only covers newly inserted rows. Materialize existing rows by fetching `materializeSql`, confirming with the user, and calling `materialize`:

```bash
# Fetch, show materializeSql, and obtain confirmation BEFORE submitting.
sa_request GET "/plans/$PLAN_ID/finalization" --save "$SA_STATE_DIR/materialization.json" || exit 1
jq '.body.result | {sourceTable, mode, materializeSql}' "$SA_STATE_DIR/materialization.json"
```

After approval of the displayed materialization SQL:

```bash
PAYLOAD=$(jq -e '.body.result.materializeSql | select(type == "string" and length > 0) | {command:"materialize",expectedSql:.}' "$SA_STATE_DIR/materialization.json") || exit 1
sa_request PATCH "/plans/$PLAN_ID/finalization/status" --data "$PAYLOAD" || exit 1
```

Poll `GET $SA/plans/$PLAN_ID/finalization` checking `.result.materialization.status` while `not_started` or `running`, stopping on `complete`, `failed` (check `materialization.error`), or API error. Materializing an index or projection rewrites every part of the live table, so on large tables this can take hours — use a generous wall-clock deadline and never poll faster than every 5 seconds:

```bash
# 4 hour deadline — safe cap for materializing over a large live table.
DEADLINE=$(( $(date +%s) + 14400 ))
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
  BODY=$(sa_request GET "/plans/$PLAN_ID/finalization") || exit 1
  STATUS=$(printf '%s' "$BODY" | jq -r '.result.materialization.status // empty')
  echo "${STATUS:-NO_STATUS}"
  case "$STATUS" in
    not_started|running)
      sleep 15
      ;;
    complete|failed)
      printf '%s\n' "$BODY" | jq '.result.materialization'
      break
      ;;
    *)
      printf '%s\n' "$BODY"
      break
      ;;
  esac
done
```

If the deadline is reached before a terminal status, report the last observed `materialization.status` to the user and offer to keep polling before deciding whether to proceed.

---

### Step 8: Clean Up Sandbox Tables

Wait until the new schema has been verified under real traffic. For `cutover` plans, **cleanup drops the original table in the sandbox and permanently removes rollback capability.**

1. Fetch `GET $SA/plans/$PLAN_ID/finalization` and verify `availability.cleanup.allowed` is `true`.
2. **Show `cleanupSql` and the rollback warning to the user and get explicit confirmation.**
3. Send `cleanup`:

```bash
# Fetch and show cleanupSql and its rollback implications; pause for consent.
sa_request GET "/plans/$PLAN_ID/finalization" --save "$SA_STATE_DIR/cleanup.json" || exit 1
jq -e '.body.result.availability.cleanup.allowed == true' "$SA_STATE_DIR/cleanup.json" >/dev/null || exit 1
jq '.body.result | {sourceTable, cleanupSql}' "$SA_STATE_DIR/cleanup.json"
```

Only after the user approves that exact cleanup SQL:

```bash
PAYLOAD=$(jq -e '.body.result.cleanupSql | select(type == "string" and length > 0) | {command:"cleanup",expectedSql:.}' "$SA_STATE_DIR/cleanup.json") || exit 1
sa_request PATCH "/plans/$PLAN_ID/finalization/status" --data "$PAYLOAD" || exit 1
```

After cleanup, finalization status is `cleaned_up` and plan status is `complete`.

---

## Troubleshooting

| Status | Meaning |
| --- | --- |
| `400` | Invalid request body (`issues` lists fields) or inapplicable operation (`code`, e.g. `PROMOTION_NOT_APPLICABLE`). |
| `401` | Invalid or deleted API key ID / secret. |
| `403` | Wrong org, missing permission, Schema Advisor not enabled, AI features disabled, or IP not on allow list. |
| `404` | Wrong service, plan, benchmark, or recommendation ID. |
| `409` | Plan not in the required state (`code`, e.g. `PLAN_NOT_READY`, `FINALIZATION_SQL_CHANGED`). |
| `429` | Rate limited — wait `Retry-After` seconds before retrying. |
| `200` + failed status | Async operation failed — inspect `errorMessage` and `errorCode`. |
