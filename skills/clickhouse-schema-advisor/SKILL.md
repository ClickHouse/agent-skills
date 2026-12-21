---
name: clickhouse-schema-advisor
description: Use when a user wants to run ClickHouse Cloud Schema Advisor through the Cloud API — listing schema recommendations, generating a schema change plan, running impact analysis (source or ephemeral), promoting a full table rebuild, applying or rolling back finalization SQL, materializing indexes/projections, or cleaning up sandbox tables. Before starting, verify prerequisites: Schema Advisor private preview access, organization AI features enabled, and a ClickHouse Cloud API key with view-schema-advisor / manage-schema-advisor permissions (plus create-service and manage-backups for ephemeral impact analysis).
license: Apache-2.0
metadata:
  author: ClickHouse Inc
  version: "0.1.0"
---

# ClickHouse Cloud Schema Advisor (API Workflow)

Drive ClickHouse Cloud Schema Advisor end-to-end through the Cloud API: inspect recommendations, generate a plan, optionally benchmark it with impact analysis, deploy it (`cutover` full table rebuild or `in_place` `ALTER TABLE`), materialize new indexes/projections, and clean up sandbox tables.

Schema Advisor is in **private preview** and these endpoints are in beta. The workflow never advances on its own — nothing touches the production table until `apply` is explicitly called.

Full published guide (agent-friendly Markdown):
`https://clickhouse.com/docs/cloud/features/ai-ml/schema-advisor-api.md`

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

All requests use **HTTP Basic auth** (`--user "$KEY_ID:$KEY_SECRET"`) against:

```bash
SA="https://api.clickhouse.cloud/v1/organizations/$ORG_ID/services/$SERVICE_ID/schemaAdvisor"
```

Responses wrap data in `{"result": ...}` (or `{"error": ..., "issues": [...]}` on failure). Keep `requestId` from any failing response for support.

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
curl -sS --user "$KEY_ID:$KEY_SECRET" "$SA/recommendations"
# Narrow to one exact table name:
curl -sS --user "$KEY_ID:$KEY_SECRET" "$SA/recommendations?tableName=sales_analysis"
```

Generate a plan from a chosen `RECOMMENDATION_ID`:

```bash
curl -sS -X POST --user "$KEY_ID:$KEY_SECRET" \
  "$SA/recommendations/$RECOMMENDATION_ID/plans"
```

To dismiss an unwanted recommendation (only after user confirmation):
`PATCH $SA/recommendations/$RECOMMENDATION_ID/status` with `{"command":"dismiss"}`.

**Option B — From a prompt:**

`prompt` and `table` are required; `database` defaults to `default`:

```bash
curl -sS -X POST --user "$KEY_ID:$KEY_SECRET" \
  -H "Content-Type: application/json" \
  "$SA/plans" \
  -d '{"database":"default","table":"sales_analysis","prompt":"Change the primary key to match the filters we run most often"}'
```

Both return `202` with `result.planId`. Save it as `PLAN_ID`.

---

### Step 2: Poll the Plan

Poll while `status` is `planning` (max 120 attempts, 5s apart to respect OpenAPI rate limits) and give the user brief progress updates while it runs. Stop immediately on `ready`, `plan_waiting_for_approval`, `plan_failed`, `cancelled`, `dismissed`, or any API/curl error (`NO_STATUS`):

```bash
for attempt in $(seq 1 120); do
  BODY=$(curl -sS --user "$KEY_ID:$KEY_SECRET" "$SA/plans/$PLAN_ID") || { echo "curl failed"; break; }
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

Inspect `recommendedSchema` and `support`: if `support` reports `false` for benchmarking or deploying, surface `reasons` to the user before continuing.

---

### Step 3: Approve or Dismiss (Only if `plan_waiting_for_approval`)

Show `unresolvedIssues` (each has `severity`: `critical`, `warning`, or `info`) to the user and ask how to proceed. Explicitly tell the user that `critical` means the review agent thinks the change is **not safe** for this table.

```bash
# Approve (only after user confirmation):
curl -sS -X PATCH --user "$KEY_ID:$KEY_SECRET" \
  -H "Content-Type: application/json" \
  "$SA/plans/$PLAN_ID/status" \
  -d '{"command":"approve"}'

# Dismiss (only after user confirmation — removes plan and drops sandbox tables):
curl -sS -X PATCH --user "$KEY_ID:$KEY_SECRET" \
  -H "Content-Type: application/json" \
  "$SA/plans/$PLAN_ID/status" \
  -d '{"command":"dismiss"}'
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
RESP=$(curl -sS -X POST --user "$KEY_ID:$KEY_SECRET" \
  -H "Content-Type: application/json" \
  "$SA/plans/$PLAN_ID/benchmarks" \
  -d '{"target":"ephemeral"}')
BENCHMARK_ID=$(printf '%s' "$RESP" | jq -r '.result.benchmarkId // empty')
```

Poll until `completed`, `failed`, or `cancelled` (stop on any error), and report status transitions (`creating_ephemeral_service`, `extracting_workload`, `materializing_data`, `tables_ready`, `running`) to the user so they know what is happening.

Use a wall-clock deadline rather than a fixed attempt count: `ephemeral` runs provision and restore a temporary service (`creating_ephemeral_service`) and then materialize the sample data (`materializing_data`) before query replay begins, and either of those can take tens of minutes on their own — far longer than the active `running` phase. Keep every `sleep` at or above the 5-second minimum and use a longer interval during the slow provisioning/restore states so the poll loop stays comfortably under rate limits over long runs:

```bash
# 2 hour deadline — safe cap for ephemeral provisioning + restore + replay.
# `source` runs almost always finish in a fraction of this but share the cap.
DEADLINE=$(( $(date +%s) + 7200 ))
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
  [ -n "$BENCHMARK_ID" ] || break
  BODY=$(curl -sS --user "$KEY_ID:$KEY_SECRET" "$SA/plans/$PLAN_ID/benchmarks/$BENCHMARK_ID") || { echo "curl failed"; break; }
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
curl -sS --user "$KEY_ID:$KEY_SECRET" "$SA/plans/$PLAN_ID/finalization" \
  | jq '.result | {mode, status, availability, sourceTable, applySql}'
```

- **`mode == "cutover"` (full table rebuild):** Run promotion before `apply`. Promotion copies data into a new table without changing the live table.
  - `candidate`: `"auto"` (default, reuses benchmark table if compatible), `"reuseBenchmark"`, or `"create"`.
  - `verification`: `"rowCount"` (faster) or `"checksum"` (scans both tables).
- **`mode == "in_place"` (`ALTER TABLE`):** Skip promotion (`POST .../promotion` fails with `PROMOTION_NOT_APPLICABLE`).

```bash
curl -sS -X POST --user "$KEY_ID:$KEY_SECRET" \
  -H "Content-Type: application/json" \
  "$SA/plans/$PLAN_ID/promotion" \
  -d '{"candidate":"auto","verification":"rowCount"}'
```

`202` means promotion started; `200` means a promotion is already running. Poll `GET $SA/plans/$PLAN_ID/promotion` and share progress updates with the user until `status` is `completed` (check `verification.result == "matched"`), `failed`, or `cancelled`. Promotion copies the full source table into the sandbox, so on large tables this can take hours — use a generous wall-clock deadline and never poll faster than every 5 seconds:

```bash
# 4 hour deadline — safe cap for a full-table copy of a large source table.
DEADLINE=$(( $(date +%s) + 14400 ))
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
  BODY=$(curl -sS --user "$KEY_ID:$KEY_SECRET" "$SA/plans/$PLAN_ID/promotion") || { echo "curl failed"; break; }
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
FINAL=$(curl -sS --user "$KEY_ID:$KEY_SECRET" "$SA/plans/$PLAN_ID/finalization")
APPLY_SQL=$(printf '%s' "$FINAL" | jq -r '.result.applySql')

curl -sS -X PATCH --user "$KEY_ID:$KEY_SECRET" \
  -H "Content-Type: application/json" \
  "$SA/plans/$PLAN_ID/finalization/status" \
  -d "$(jq -n --arg sql "$APPLY_SQL" '{command:"apply", expectedSql:$sql}')"
```

- If this returns `409` with `code: "FINALIZATION_SQL_CHANGED"`, re-fetch `GET .../finalization`, show the updated `applySql`, and get fresh user confirmation before retrying.
- **Rollback (`cutover` only, before cleanup):** Re-fetch `GET .../finalization` (the `applySql` changes after the first swap), confirm with the user, and call `apply` again with the new `expectedSql`.

---

### Step 7: Materialize Existing Data (`in_place` Indexes/Projections Only)

For `in_place` plans that add an index or projection, `apply` only covers newly inserted rows. Materialize existing rows by fetching `materializeSql`, confirming with the user, and calling `materialize`:

```bash
FINAL=$(curl -sS --user "$KEY_ID:$KEY_SECRET" "$SA/plans/$PLAN_ID/finalization")
MATERIALIZE_SQL=$(printf '%s' "$FINAL" | jq -r '.result.materializeSql')

curl -sS -X PATCH --user "$KEY_ID:$KEY_SECRET" \
  -H "Content-Type: application/json" \
  "$SA/plans/$PLAN_ID/finalization/status" \
  -d "$(jq -n --arg sql "$MATERIALIZE_SQL" '{command:"materialize", expectedSql:$sql}')"
```

Poll `GET $SA/plans/$PLAN_ID/finalization` checking `.result.materialization.status` while `not_started` or `running`, stopping on `complete`, `failed` (check `materialization.error`), or API error. Materializing an index or projection rewrites every part of the live table, so on large tables this can take hours — use a generous wall-clock deadline and never poll faster than every 5 seconds:

```bash
# 4 hour deadline — safe cap for materializing over a large live table.
DEADLINE=$(( $(date +%s) + 14400 ))
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
  BODY=$(curl -sS --user "$KEY_ID:$KEY_SECRET" "$SA/plans/$PLAN_ID/finalization") || { echo "curl failed"; break; }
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
FINAL=$(curl -sS --user "$KEY_ID:$KEY_SECRET" "$SA/plans/$PLAN_ID/finalization")
CLEANUP_SQL=$(printf '%s' "$FINAL" | jq -r '.result.cleanupSql')

curl -sS -X PATCH --user "$KEY_ID:$KEY_SECRET" \
  -H "Content-Type: application/json" \
  "$SA/plans/$PLAN_ID/finalization/status" \
  -d "$(jq -n --arg sql "$CLEANUP_SQL" '{command:"cleanup", expectedSql:$sql}')"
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
