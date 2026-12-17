---
name: clickstack-otel-collector
description: Use when a user wants to wire an OpenTelemetry collector into a Managed ClickStack service on ClickHouse Cloud, either by deploying a new local collector (Docker run or Docker Compose) or by configuring their own existing collector, then send rich synthetic telemetry and verify it is visible in ClickStack.
license: Apache-2.0
metadata:
  author: ClickHouse Inc
  version: "0.7.0"
  clickhousectl-version: "1.0.0"
---

Last updated 2026-12-11 for clickhousectl 1.0.0. (update the CLI with `clickhousectl update`, update skills with `clickhousectl skills`)

# Set up an OpenTelemetry collector for Managed ClickStack

This skill wires an OpenTelemetry collector into a Managed ClickStack service running on
ClickHouse Cloud, sends rich synthetic telemetry through it, and confirms the data is actually
visible in ClickStack. It uses [`clickhousectl`](https://clickhouse.com/docs/interfaces/cli)
for all cloud and SQL operations.

**Scope.** This skill supports two paths, chosen in Step 0:

1. **Deploy a new collector** locally. You can do this **two ways: individual `docker` commands,
   or a `docker compose` file** (recommended, fewer commands and one file to start/stop). Make the
   user aware of both up front and let them pick in Step 0; do not assume plain `docker`. Either
   way runs the ClickStack distribution of the collector, preconfigured for Managed ClickStack.
2. **Configure your own existing collector** by adding the ClickHouse exporter configuration.
   We give you the exact config to drop in; you reload your collector. Use this if you already
   run a collector in a **gateway** role.

A full Kubernetes deployment (Helm, secrets in K8s Secrets) is out of scope here; the config
we generate in path 2 can be applied to a collector running anywhere.

The end state is:

- A dedicated `hyperdx_ingest` SQL user on the target service, with exactly the grants the
  collector needs (it creates the `otel.*` schema on first write).
- A collector forwarding logs, traces, and metrics into the `otel` database on the service,
  either the new local ClickStack collector or your existing one.
- Rich synthetic telemetry across several services, severities, span statuses, and metric
  types, so ClickStack's Search, Service Map, and dashboards have something real to show.
- The service confirmed **awake**, and the user walked through the ClickStack onboarding in the
  Cloud console so they can actually *see* their data.

Secrets (the OTLP auth token and the SQL password) are generated locally, written **once** to a
`0600` env file, and passed to Docker via `--env-file`. They are never pasted into the chat,
never passed with `docker run -e`, and never echoed back after creation.

Follow these steps in order. Each step depends on state established by the previous one.

---

## Step 0: Choose your path

Ask the user two short questions before doing anything else, because they determine which later
steps run.

**Question 1: Do you already have an OpenTelemetry collector running in a gateway role?**

- **No, set one up for me.** -> the **new-collector** path. Continue to Question 2.
- **Yes, I have one.** -> the **existing-collector** path. Skip Question 2 (it does not apply),
  and in Step 6 you will configure their collector rather than deploy a new one.

**Question 2 (new-collector path only): Run the collector with individual Docker commands, or a
Docker Compose file?**

- **Docker Compose (recommended).** Fewer commands, one file to start and stop, easiest to
  re-run. Best if `docker compose` is available.
- **Individual Docker commands.** Use if Compose is not installed or you prefer explicit
  commands.

Record the answers as `COLLECTOR_PATH` (`new` or `existing`) and, for the new path,
`DEPLOY_MODE` (`compose` or `run`). Refer back to them in Step 6 and Step 7.

---

## Step 1: Batch the permissions up front

Coding agents prompt for approval the first time they see each shell command. To avoid
interrupting the user every few steps, ask them once, up front, to allowlist the command
prefixes below (the "always allow for this project / session" option in their agent). There are
no destructive operations and nothing targets anything outside this project or their ClickHouse
Cloud service.

| Command prefix | Used for | Needed when |
| --- | --- | --- |
| `openssl rand …` | generate the OTLP token and SQL password | always |
| `clickhousectl cloud …` | auth, resolve the service, run SQL via the Query API | always |
| `jq …` | parse JSON from `clickhousectl` | always |
| `docker …` / `docker compose …` | run/inspect the collector and the telemetry generator | new-collector path, and the optional telemetry check |
| `curl …` | local health check against `localhost:13133` (and installing `clickhousectl` if missing) | new-collector path |

Tell the user, in your own words: *"If your agent supports it, choose 'always allow' for each
of these the first time it asks. The whole run is read-only against your machine except for the
collector container, and write operations against ClickHouse are limited to creating the ingest
user and the `otel` schema."*

If the user is on the existing-collector path and does not want to run the optional telemetry
check, you can drop `docker` and `curl` from the list.

**Two approvals are semantic, not prefix-based, so allowlisting won't pre-clear them.** Warn the
user to expect these and approve them explicitly when they appear:

- The `clickhousectl` install in Step 3 uses `curl … | sh`, which many agent sandboxes flag as
  "downloading and running untrusted code" regardless of any `curl` allowlist rule.
- The `CREATE USER` / `GRANT` in Step 5 may be flagged as "modifying shared production
  infrastructure," again independent of the `clickhousectl` prefix rule.

Neither is solved by the table above; they are one-time, intentional, and safe to approve.

Then continue.

---

## Step 2: Confirm the target service and lay down the secrets file

The user's prompt contains a service identifier, either a service ID (UUID) or a service name.
Treat that value as `SERVICE_REF`.

Create a working directory and a **`0600` env file** that will hold all configuration and
secrets for this run. The key names match exactly what the collector image reads, so this same
file is passed straight to `docker run --env-file` (or referenced by Compose) in Step 6. Write
it under a tight `umask` so the secret is never briefly world-readable:

```bash
WORKDIR="${WORKDIR:-$HOME/clickstack-otel-collector}"
mkdir -p "$WORKDIR" && chmod 700 "$WORKDIR"
ENV_FILE="$WORKDIR/collector.env"

# Generate secrets WITHOUT printing them; write straight into a private file.
( umask 177
  {
    echo "SERVICE_REF=$SERVICE_REF"
    echo "OTLP_AUTH_TOKEN=$(openssl rand -hex 32)"
    echo "CLICKHOUSE_USER=hyperdx_ingest"
    echo "CLICKHOUSE_PASSWORD=$(openssl rand -hex 24)Aa1-"
    echo "HYPERDX_OTEL_EXPORTER_CLICKHOUSE_DATABASE=otel"
  } > "$ENV_FILE"
)
chmod 600 "$ENV_FILE"
ls -l "$ENV_FILE"
```

Two things about these values matter and are easy to get wrong:

- **Key names are exact.** The collector reads `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD`,
  `CLICKHOUSE_ENDPOINT`, and `HYPERDX_OTEL_EXPORTER_CLICKHOUSE_DATABASE`. Store the SQL password
  under `CLICKHOUSE_PASSWORD` (not a custom name); if it is missing, the collector starts with an
  **empty** password and dies with `code: 516, Authentication failed`.
- **The password charset is constrained from three directions at once.** ClickHouse Cloud rejects
  passwords without at least one uppercase character and one special character, so a plain hex
  string fails at `CREATE USER`. At the same time, the collector's migration tool embeds the
  password in a connection URL, so `@`, `:`, `/`, `?`, `#`, and `%` corrupt it (symptom:
  `code: 516` at startup even though the password is "correct"). The recipe above is random hex
  (lowercase + digits) plus the suffix `Aa1-`, which adds the required uppercase, a digit, and a
  **URL-unreserved** special character (`-`). The OTLP token has no such rules (it is just a
  bearer token), so plain hex is fine for it.

The env file uses **bare `KEY=VALUE` lines with no quotes**: Docker's `--env-file` does not do
shell parsing, so any quotes you add become part of the value.

On the **existing-collector path** the `OTLP_AUTH_TOKEN` is not used by your collector (auth on
your receiver is your own setup); it is generated only so the same file works if you later switch
to the local collector. The `CLICKHOUSE_*` values are still used: they go into the exporter
config you add to your collector in Step 6.

**Every later step runs in a fresh shell, so `WORKDIR`, `ENV_FILE`, and the working directory do
not persist, and `WORKDIR`/`ENV_FILE` are not stored inside the env file, so sourcing it can't
recover them.** Begin each subsequent step's shell with this **standard preamble**, which
re-derives the paths from the deterministic default, switches into `$WORKDIR` (so `clickhousectl`
reuses the saved credentials and org pin across shells), and loads the config:

```bash
WORKDIR="${WORKDIR:-$HOME/clickstack-otel-collector}"; ENV_FILE="$WORKDIR/collector.env"
cd "$WORKDIR" && set -a && . "$ENV_FILE" && set +a
```

Running `clickhousectl` from `$WORKDIR` keeps project-local credentials and organization pins
together across fresh shells and avoids running from `$HOME` itself (which `cloud use` refuses).
If you chose a non-default `WORKDIR`, set it explicitly at the top of every step (the
`${WORKDIR:-…}` default only covers the standard location). Later steps refer to this as "the
standard preamble".

**Confirm with the user** that `SERVICE_REF` is correct. Tell them the working directory and that
`collector.env` (mode `0600`) now holds the OTLP token and the SQL password. Do **not** print
either secret. If they want to see a value, point them at the file
(`grep OTLP_AUTH_TOKEN "$ENV_FILE"`).

If the user supplied their own token or password, write those into the file instead of the
generated ones, but keep the same `0600` discipline and make sure any custom password still meets
the charset rules above.

---

## Step 3: Authenticate `clickhousectl` and pin the organization

Check `clickhousectl` is on `PATH`. Run this presence check **on its own**, not chained to the
installer: the `|| curl … | sh` form drags a harmless check into a compound command that sandboxes
deny wholesale as an untrusted-code download.

```bash
which clickhousectl
```

Only if that prints nothing, install it (the user may need to approve this explicitly, see Step 1):

```bash
curl -fsSL https://clickhouse.com/cli | sh
```

Switch into `$WORKDIR` and check existing authentication and project pins before prompting the
user:

```bash
WORKDIR="${WORKDIR:-$HOME/clickstack-otel-collector}"
cd "$WORKDIR" && clickhousectl cloud auth status && clickhousectl cloud use
```

`auth status` always exits `0` — inspect its output (`active`, `summary`, and `write_access`).
This skill needs two things:

1. **API key write access.** Browser OAuth (`cloud auth login`) is **read-only** and cannot bind
   the Query API endpoint or run write DDL (`CREATE USER`, `GRANT`).
2. **A pinned organization.** Cloud commands never auto-detect an organization, even when
   credentials reach only one; without `--org` or a pin, they exit `2`.

If `auth status` already shows verified API-key write access and `cloud use` shows the target
organization pinned, skip ahead to the confirmation check below. Otherwise, authenticate using one
of the two flows below from `$WORKDIR` (never `$HOME` itself, since `cloud use` refuses `$HOME` —
`cd "$WORKDIR"` in every fresh shell so `.clickhouse/context.json` and `.clickhouse/credentials.json`
are read and written inside `$WORKDIR`):

### Option 1: Short-lived scoped key via `cloud access` (preferred for interactive agents)

1. If `cloud auth status` shows no valid OAuth login, have the user sign in via browser:

   ```bash
   clickhousectl cloud auth login
   ```

2. List organizations, then pin the target organization from `$WORKDIR`:

   ```bash
   WORKDIR="${WORKDIR:-$HOME/clickstack-otel-collector}"
   cd "$WORKDIR" && clickhousectl cloud org list
   ```

   ```bash
   WORKDIR="${WORKDIR:-$HOME/clickstack-otel-collector}"
   cd "$WORKDIR" && clickhousectl cloud use --org <org-id-or-name>
   ```

3. Inspect assignable roles, then request a short-lived browser-approved API key from `$WORKDIR`.
   The granted role(s) need permissions to view services, view API keys, and manage Query API
   endpoints (for example, the **Admin** role, or the narrowest role(s) from `cloud access roles`
   covering those permissions):

   ```bash
   WORKDIR="${WORKDIR:-$HOME/clickstack-otel-collector}"
   cd "$WORKDIR" && clickhousectl cloud access roles
   ```

   ```bash
   WORKDIR="${WORKDIR:-$HOME/clickstack-otel-collector}"
   cd "$WORKDIR" && clickhousectl cloud access request --purpose "Set up ClickStack OpenTelemetry collector"
   # Or propose specific role(s) from `cloud access roles`:
   # cd "$WORKDIR" && clickhousectl cloud access request --perms role:<role-uuid> --purpose "Set up ClickStack OpenTelemetry collector"
   ```

The user approves the request in their browser, and `clickhousectl` saves the key for `$WORKDIR`
automatically without any secret ever touching chat or shell history. It remains active until expiry.

### Option 2: Static API key (alternative)

**Do not ask the user to paste their API key and secret into the chat.** Anything pasted into the
conversation lives in the transcript and has to be rotated afterward. Instead, ask them to
authenticate in a **separate terminal in `$WORKDIR`**, then tell you when they are done:

> I need a ClickHouse Cloud **Admin** API key to bind the Query API endpoint, create the ingest
> user, and verify the data. Please don't paste it here. Instead:
>
> 1. In the [Cloud console](https://console.clickhouse.cloud), open **Settings (gear icon) →
>    API Keys → Create API Key**, and give it the **Admin** role (needed to view API keys and bind
>    the per-service Query API endpoint that `cloud clickhouse query` uses on first call).
> 2. In a **separate terminal**, `cd` into `<WORKDIR>` (the same working directory) and run:
>
>    ```bash
>    clickhousectl cloud auth login --interactive
>    ```
>
> 3. Tell me when that's done and I'll pin the organization and re-check the auth status.

Then list organizations and pin the target organization from `$WORKDIR`:

```bash
WORKDIR="${WORKDIR:-$HOME/clickstack-otel-collector}"
cd "$WORKDIR" && clickhousectl cloud org list
```

```bash
WORKDIR="${WORKDIR:-$HOME/clickstack-otel-collector}"
cd "$WORKDIR" && clickhousectl cloud use --org <org-id-or-name>
```

(If the user already exports `CLICKHOUSE_CLOUD_API_KEY` and `CLICKHOUSE_CLOUD_API_SECRET` in their
environment, `clickhousectl` picks them up automatically — just pin the organization from `$WORKDIR`
with `cloud use --org`.)

### Confirm auth and org pin

From `$WORKDIR`, check auth status and confirm with a real service list call:

```bash
WORKDIR="${WORKDIR:-$HOME/clickstack-otel-collector}"
cd "$WORKDIR" && clickhousectl cloud auth status && \
  clickhousectl cloud clickhouse list --json | jq -r '.[].name'
```

If the list returns your services, you are authenticated and pinned to the right organization;
continue. Every subsequent fresh shell that starts with the standard preamble (`cd "$WORKDIR"`)
automatically reuses the saved credentials and org pin. The actual resolution of `SERVICE_REF`
happens in Step 4.

---

## Step 4: Resolve the service and capture the HTTPS endpoint

Run the standard preamble (Step 2) so the working directory, paths, and config are loaded in this
shell, then resolve the service. `cloud clickhouse get --clickhouse` accepts either a service UUID
or an exact service name (keep the double quotes: service names can contain spaces or apostrophes,
e.g. `"Alex's test"`):

```bash
WORKDIR="${WORKDIR:-$HOME/clickstack-otel-collector}"; ENV_FILE="$WORKDIR/collector.env"
cd "$WORKDIR" && set -a && . "$ENV_FILE" && set +a

clickhousectl cloud clickhouse get --clickhouse "$SERVICE_REF" --json > "$WORKDIR/svc.json"
```

Extract the values you need, coercing the port to an integer. The port serializes as a float
(`8443.0`); if `:8443.0` leaks into the endpoint the collector's ClickHouse exporter cannot dial
it:

```bash
SERVICE_ID=$(jq -r '.id' "$WORKDIR/svc.json")
SERVICE_NAME=$(jq -r '.name' "$WORKDIR/svc.json")
STATE=$(jq -r '.state' "$WORKDIR/svc.json")
CLICKHOUSE_ENDPOINT=$(jq -r '.endpoints[] | select(.protocol=="https")
  | "https://\(.host):\(.port | tonumber | floor)"' "$WORKDIR/svc.json")

# Persist the resolved values back into the env file for later steps and docker --env-file.
# Append only if the key is not already present, so a second run does not duplicate lines.
grep -q '^SERVICE_ID=' "$ENV_FILE" || echo "SERVICE_ID=$SERVICE_ID" >> "$ENV_FILE"
grep -q '^CLICKHOUSE_ENDPOINT=' "$ENV_FILE" || echo "CLICKHOUSE_ENDPOINT=$CLICKHOUSE_ENDPOINT" >> "$ENV_FILE"
printf 'service=%q state=%s endpoint=%s\n' "$SERVICE_NAME" "$STATE" "$CLICKHOUSE_ENDPOINT"
```

`STATE` must be `running` (or `idle`, which wakes automatically on query). If it is `stopped`,
confirm with the user and either start it with
`clickhousectl cloud clickhouse start --clickhouse "$SERVICE_ID" --wait` or ask them to start it in
the console; if it is `starting`, wait until it is ready before proceeding. ClickHouse Cloud
services **idle-suspend**, so even a "running" service can be asleep; the next query both checks
reachability and wakes it:

```bash
clickhousectl cloud clickhouse query --clickhouse "$SERVICE_ID" --query "SELECT version()"
```

A successful response confirms the service is awake and that the Query API endpoint accepts the
active API key. On first use with an API key, `clickhousectl` binds the active API key to the
service's Query API endpoint (`Binding the authenticated API key to the Query API endpoint for
service '<name>'...`), creating no new key — this is expected.

---

## Step 5: Create the `hyperdx_ingest` SQL user and grant it `otel.*`

This step is the same on both paths: the collector (new or existing) authenticates to ClickHouse
as `hyperdx_ingest`. Run the standard preamble (Step 2) so `$WORKDIR`, `$SERVICE_ID`, and
`$CLICKHOUSE_PASSWORD` are set.

> **Expect an approval prompt here.** The `CREATE USER` / `GRANT` statements below are DDL against
> a Cloud service, so some agent sandboxes flag them as "modifying shared production
> infrastructure" even when `clickhousectl` is allowlisted. This is expected; the operations are
> scoped to a single dedicated ingest user and the `otel` schema, and the user should approve them
> explicitly when prompted.

**Never put the plaintext password in the SQL. Hash it locally and use `sha256_hash`.** Two
problems rule out `IDENTIFIED WITH sha256_password BY '$CLICKHOUSE_PASSWORD'`: the secret would
land in the process arg list (visible in `ps`) and shell history, and, critically, **the Query API
echoes the failing statement verbatim in its error JSON**, so any error (a transient failure, a
charset slip) leaks the password into output an agent may surface. Passing it over stdin does not
help, the error echo still contains it. Instead compute the SHA-256 hash of the password locally
(`sha256_hash` stores exactly what `sha256_password` would, so the collector still logs in with the
plaintext from the env file) and put only the **hash** in the statement. A hash is non-reversible,
so even an echoed error cannot leak the password:

```bash
WORKDIR="${WORKDIR:-$HOME/clickstack-otel-collector}"; ENV_FILE="$WORKDIR/collector.env"
cd "$WORKDIR" && set -a && . "$ENV_FILE" && set +a

# SHA-256 of the password. openssl is already a dependency; this is portable (macOS + Linux).
# Only this hash ever reaches SQL, output, or `ps`; the plaintext stays in the env file.
PW_HASH=$(printf %s "$CLICKHOUSE_PASSWORD" | openssl dgst -sha256 | awk '{print $NF}')

# Send statements ONE AT A TIME: the Query API runs over HTTP and rejects multi-statement input
# ("Multi-statements are not allowed"), so a single ; -separated batch fails.
clickhousectl cloud clickhouse query --clickhouse "$SERVICE_ID" --query \
  "CREATE USER IF NOT EXISTS hyperdx_ingest IDENTIFIED WITH sha256_hash BY '$PW_HASH'"
# Re-run safe: force the password to this run's value if the user already existed.
clickhousectl cloud clickhouse query --clickhouse "$SERVICE_ID" --query \
  "ALTER USER hyperdx_ingest IDENTIFIED WITH sha256_hash BY '$PW_HASH'"
```

Grant the least privilege the collector needs to create and write the `otel.*` schema. On the
current image the schema migrations and their version table also live in `otel`, so `otel.*` is
sufficient (this statement carries no secret):

```bash
clickhousectl cloud clickhouse query --clickhouse "$SERVICE_ID" --query \
  "GRANT SELECT, INSERT, CREATE DATABASE, CREATE TABLE, CREATE VIEW ON otel.* TO hyperdx_ingest"
```

> **Older image builds:** some earlier collector versions ran their goose migrations against a
> version table in the `default` database, so startup looped on `ACCESS_DENIED` until `default.*`
> was also granted. If you see `ACCESS_DENIED` referencing `default` in the collector logs
> (Step 6), add this and restart the container:
>
> ```bash
> clickhousectl cloud clickhouse query --clickhouse "$SERVICE_ID" --query \
>   "GRANT SELECT, INSERT, CREATE TABLE ON default.* TO hyperdx_ingest"
> ```

Verify:

```bash
clickhousectl cloud clickhouse query --clickhouse "$SERVICE_ID" --query "SHOW GRANTS FOR hyperdx_ingest"
```

You should see `GRANT SELECT, INSERT, CREATE DATABASE, CREATE TABLE, CREATE VIEW ON otel.* TO
hyperdx_ingest`.

---

## Step 6: Set up the collector

Read [Collector setup](references/collector.md) and follow the path selected in Step 0.
Use the Step 2 preamble and confirm that a newly deployed collector is healthy before Step 7.

## Steps 7–9: Verify ingestion and hand off

Follow [Verification and handoff](references/verification.md) to send synthetic telemetry,
verify ingestion, complete onboarding in ClickStack, and summarize the setup without exposing
secrets. Run the cleanup instructions only if the user explicitly requests cleanup.
