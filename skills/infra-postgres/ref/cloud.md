# ClickHouse Cloud Postgres

Managed Postgres services in ClickHouse Cloud, controlled with `clickhousectl cloud postgres`. Follow these steps in order; the day-2 operations table at the end covers ongoing management.

## Step 1: Authenticate

Check existing credentials and project pins first:

```bash
clickhousectl cloud auth status
clickhousectl cloud use
```

`auth status` always exits 0 and reports `active`, `summary`, and `write_access`. If the user has no ClickHouse Cloud account, point them to https://clickhouse.cloud (or `clickhousectl cloud auth signup`) first.

Browser OAuth is **read-only**, so Cloud Postgres write operations (create, update, delete, restore, etc.) require an API key with the required permissions (check `<command> --help`). Use one of two options:

1. **Short-lived scoped key via OAuth (`cloud access`, preferred for interactive agents):**
   Have the user sign in with `clickhousectl cloud auth login`, list organizations (`clickhousectl cloud org list`), pin the project's organization (`clickhousectl cloud use --org <org-id-or-name>`), inspect assignable roles (`clickhousectl cloud access roles`), and request browser approval for a scoped key saved directly to `.clickhouse/credentials.json`:

   ```bash
   clickhousectl cloud access request --purpose "Create and manage ClickHouse Cloud Postgres service"
   # Or propose specific roles from `cloud access roles`:
   clickhousectl cloud access request --perms role:<role-uuid> --purpose "Create and manage ClickHouse Cloud Postgres service"
   ```

   `cloud access` always uses OAuth and honours `--org` / the `cloud use` org pin. The approval URL prints to stderr even in JSON mode; the default wait is `120` s (`--timeout-seconds`, capped by the server's 10-minute deadline). Expired grants exit 4 before sending a request.

2. **Static API key (headless/CI or console key):**
   Guide the user to create an API key in the ClickHouse Cloud console (**Settings → API Keys → Create API Key**, Admin role) and run the login in a **separate terminal in the same working directory** so the secret never enters the chat session:

   ```bash
   clickhousectl cloud auth login --interactive
   ```

   Alternatively, set `CLICKHOUSE_CLOUD_API_KEY` and `CLICKHOUSE_CLOUD_API_SECRET` as environment variables (or in a git-ignored `.env` in cwd or the project root). Precedence, first wins: `--api-key`/`--api-secret` flags → `.clickhouse/credentials.json` → env vars → `.env` → OAuth. A rejected saved API key (HTTP 401) exits 4 without falling back to OAuth.

Verify credentials:

```bash
clickhousectl cloud auth status
clickhousectl cloud auth whoami
```

`auth whoami` exits 4 if the active credentials are rejected.

### Pin the organization (required)

**Cloud commands never auto-detect an organization, even when credentials reach only one.** Without `--org` or a project pin, commands exit 2 before sending a request.

List organizations, confirm the right one with the user if there are multiple, and pin it from the project directory:

```bash
clickhousectl cloud org list
clickhousectl cloud use --org <org-id-or-name>
```

Pins are saved to `.clickhouse/context.json` in the project root (discovery walks up to the nearest `.clickhouse/` and refuses `$HOME`; run `clickhousectl local init` in the project directory if needed to isolate pins). You can also pin a default Postgres service (`clickhousectl cloud use --postgres <id-or-name>`), inspect pins (`clickhousectl cloud use`), or clear them (`clickhousectl cloud use --clear [org|clickhouse|postgres]`). Destructive and disruptive commands (`delete`, `reset-password`, `restart`, `switchover`, `promote`, and `private-endpoint delete`) **ignore the service pin** and require `--postgres <id-or-name>` explicitly.

## Step 2: Create a Postgres service

`--name`, `--region`, and `--size` are required. Pass `--wait` to block until the service is ready:

```bash
clickhousectl cloud postgres create \
  --name <service-name> \
  --region us-east-1 \
  --size r6gd.medium \
  --pg-version 18 \
  --wait
```

Options to surface when relevant:
- `--provider aws|gcp` — cloud provider (default: `aws`; GCP is in private preview and uses GCP region and size names, e.g. `c4-standard-lssd-4`)
- `--pg-version 19|18|17` — Postgres major version
- `--ha-type none|async|sync` — high availability
- `--standby-count <n>` — hot standbys: `none` takes 0, `async` 1, `sync` 1 or 2; defaults to the highest the HA type takes
- `--ip-allow <IP_OR_CIDR:PORTS[=DESCRIPTION]>` — IPv4 access rule (repeatable); `PORTS` is `5432` (Postgres), `6432` (PgBouncer), or a range like `5432..6432`
- `--block-public-access` — create with no access rules
- `--tag key=value` — resource tags (repeatable)
- `--pg-config-file <path>` / `--pg-bouncer-config-file <path>` — JSON files with initial runtime config
- `--wait-timeout <seconds>` — longest wait in seconds across every phase (default `600`)

**Omitting `--ip-allow` allows all addresses on 5432 and 6432.** For production, pass `--ip-allow` rules instead; once any rule is given, only the listed rules apply, so add one for each port the application uses.

The size is validated server-side, and a rejected size returns the list of valid ones; if the user is unsure what regions are available, check the ClickHouse Cloud console or docs rather than guessing.

For production, also turn on deletion protection once the service exists: `cloud postgres update --postgres <id-or-name> --deletion-protection true` (only for organizations with deletion protection enabled). `delete` is then rejected until it is turned off.

**The `create` output contains the password and connection string, and they are returned only once.** Save them to `.env` immediately (e.g. as `DATABASE_URL`) and make sure `.env` is gitignored. `get` never returns credentials; if they are lost, `reset-password` (Step 3) is the only way back.

`--wait` blocks until `state` is `running` (streaming NDJSON progress to stderr in JSON mode) and keeps the one-time `password` and `connectionString` in the final JSON output. If the command is killed mid-wait in JSON mode, nothing is printed to stdout — recover with `reset-password`. If `--wait` times out (exit `1`, error code `timeout`), stdout still prints the accepted service with `next` so you can keep polling.

Without `--wait`, `create` returns before the service is usable; poll until `state` is `running`:

```bash
clickhousectl cloud postgres list --json      # --filter name=<service-name> to narrow it
clickhousectl cloud postgres get --postgres <id-or-name> --json
```

`get` shows the host and username. Connections use port 5432, database `postgres`, and TLS.

## Step 3: Connect

Fetch the CA bundle for TLS verification. Use `--output`: coding agents get JSON output automatically, so redirecting stdout would write JSON rather than PEM.

```bash
clickhousectl cloud postgres certs get --postgres <id-or-name> --output ca.pem
```

Connect with psql using the host and username from `get`, and let psql prompt for the password:

```bash
psql "host=<host> port=5432 dbname=postgres user=<username> sslmode=verify-full sslrootcert=ca.pem" \
  --command "SELECT version()"
```

If psql is not installed locally, run it from the official image instead, e.g. `docker run --rm -it -v "$PWD:/work" -w /work postgres:18 psql "<connection string>"`. (`clickhousectl local postgres client --host` does not help here: it needs psql on the PATH and does not pass a password.)

If the password from `create` was lost, set a new one:

```bash
clickhousectl cloud postgres reset-password --postgres <id-or-name> --generate
```

`--generate` prints a random compliant password once; store it in `.env` immediately. (Or pass `--password <pw>`: minimum 12 characters with upper, lower, and digit.) If you embed the password in a connection URI, percent-encode it first. Run it on the primary: read replicas reject it and pick up the primary's new password.

For quick read-only checks without psql, `clickhousectl cloud postgres query --postgres <id-or-name> --query "SELECT ..."` runs SQL through the Cloud API. It accepts **OAuth only** (`cloud auth login` with no flags, done by the user in a browser) and fails while any higher-priority API key source is active. Use psql for writes and for agent workflows logged in with an API key.

## Step 4: Apply the schema

If the user developed locally first (see [local.md](local.md)), apply the same schema files to the cloud service, e.g.:

```bash
psql "host=<host> port=5432 dbname=postgres user=<username> sslmode=verify-full sslrootcert=ca.pem" \
  --file postgres/tables/schema.sql
```

## Step 5: Runtime configuration (as needed)

```bash
clickhousectl cloud postgres config get --postgres <id-or-name> --json                       # pgConfig + pgBouncerConfig
clickhousectl cloud postgres config patch --postgres <id-or-name> --set max_connections=500  # change selected pgConfig fields
clickhousectl cloud postgres config replace --postgres <id-or-name> --file config.json       # replace entire config
```

Prefer `patch` over `replace` for targeted changes. `patch --set` only touches `pgConfig`; use `--file` with a JSON file containing both `pgConfig` and `pgBouncerConfig` objects (either may be `{}`) to change PgBouncer settings, whose values are strings. `replace` sends the whole object, so start from `config get --json` output.

Exit 0 means the change was accepted, not that it is active. Read it back with `config get`. If the response says a restart is required, run `cloud postgres restart --postgres <id-or-name>`, then reconnect and confirm with `SHOW <setting>`.

## Day-2 operations

| Task | Command |
|------|---------|
| Resize | `cloud postgres update --postgres <id-or-name> --size <size> [--wait]` |
| Change HA | `cloud postgres update --postgres <id-or-name> --ha-type <type> --standby-count <n>` |
| Deletion protection | `cloud postgres update --postgres <id-or-name> --deletion-protection true\|false` |
| Rename (changes the hostname) | `cloud postgres update --postgres <id-or-name> --new-name <name>` |
| Tags | `cloud postgres update --postgres <id-or-name> --add-tag key=value --remove-tag <key>` |
| Access rules | `cloud postgres update --postgres <id-or-name> --remove-ip-allow <rule-id> --add-ip-allow <IP_OR_CIDR:PORTS>` (rule IDs from `get`) |
| Create a read replica | `cloud postgres read-replica create --postgres <source-id-or-name> --name <replica-name> [--wait]` |
| Promote replica to primary | `cloud postgres promote --postgres <replica-id-or-name> [--wait]` |
| Planned primary/standby swap (HA) | `cloud postgres switchover --postgres <id-or-name>` |
| Point-in-time restore | `cloud postgres restore --postgres <source-id-or-name> --name <new-name> --restore-target 2026-04-16T12:00:00Z [--wait]` |
| List backups | `cloud postgres backup list --postgres <id-or-name>` |
| Server logs | `cloud postgres logs --postgres <id-or-name> --from-date <RFC3339> --to-date <RFC3339>` |
| Metrics | `cloud postgres metrics --postgres <id-or-name> --from-date <RFC3339> --to-date <RFC3339>` |
| Slow query patterns | `cloud postgres slow-queries list --postgres <id-or-name> --from-date <RFC3339> --to-date <RFC3339>` |
| Slow query detail | `cloud postgres slow-queries get --postgres <id-or-name> --query-id <query-id> --db-name <db> --db-user <user> --db-operation <op>` (values from `list`) |
| Queries that waited on locks (beta) | `cloud postgres blocking-queries list --postgres <id-or-name> --from-date <RFC3339> --to-date <RFC3339>` |
| AWS private endpoint | `cloud postgres private-endpoint create --postgres <id-or-name> [--wait]`, then see `cloud postgres private-endpoint --help` |
| Restart | `cloud postgres restart --postgres <id-or-name>` |
| Delete | `cloud postgres delete --postgres <id-or-name> [--wait]` |

`--postgres` accepts either a service UUID or its exact name, and falls back to the `cloud use --postgres` pin on non-destructive commands (`delete`, `reset-password`, `restart`, `switchover`, `promote`, and `private-endpoint delete` ignore the pin and require `--postgres` explicitly). `--name` only names a new service (`create`, `restore`, `read-replica create`).

- `update --size` takes minutes; pass `--wait` to block until `size` updates (or poll `next`). `--ha-type` and `--standby-count` flip immediately in `get` while standbys provision, so `--wait` is refused with HA flags (exit 2) — verify replication via `pg_stat_replication` in `psql`.
- `restore` creates a **new** service from the source's backups at the given RFC 3339 timestamp, which must be inside the backup retention window; it does not modify the source. It copies the source's current IPv4 access rules unless `--ip-allow` or `--block-public-access` is given. Both `restore --wait` and `read-replica create --wait` block until `state` is `running`.
- `restore` and `read-replica create` return no password. A restored service starts with the source's password as it was when the restore was requested; a read replica uses the source's password and follows later resets on the source.
- `promote --wait` blocks until `isPrimary` is `true`, `delete --wait` blocks until `get` returns `resource_not_found`, and `private-endpoint create --wait` blocks until `state` is `available`. `restart` and `switchover` take no `--wait` and return when accepted: to confirm a restart, compare `SELECT pg_postmaster_start_time()` before and after; `switchover` has no `get` field confirming completion and may wait for the maintenance window.
- `blocking-queries list` takes `--from-date`/`--to-date` up to 31 days apart (with optional `--db-name`, `--db-user`, and `--app` filters) and returns results only for periods when blocking-query collection was enabled in the Cloud console.
- `delete`, `promote`, and `switchover` are disruptive, and `delete` is irreversible and runs with no confirmation prompt, from any state (it is rejected while deletion protection is on). Confirm with the user before running them, and never run `delete` unless the user explicitly asked to delete that specific service.

For performance investigations on a managed Postgres service, use the `clickhouse-managed-postgres-rca` skill if it is available.
