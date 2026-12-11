# ClickHouse Cloud Postgres

Managed Postgres in ClickHouse Cloud via `clickhousectl cloud postgres`. Run `clickhousectl <command> --help` for full flags.

## Step 1: Authenticate & pin org

Check existing state first:

```bash
clickhousectl cloud auth status   # always exits 0; read write_access
clickhousectl cloud use
```

If verified write credentials and an org pin are already active, skip to Step 2. If the user has no account, point them to https://clickhouse.cloud (or `clickhousectl cloud auth signup`).

**Interactive agent flow (preferred — `cloud access` loop):**

1. Sign in via browser if needed (OAuth is read-only):
   ```bash
   clickhousectl cloud auth login
   ```
2. List orgs and pin one (required — Cloud commands never auto-detect an org):
   ```bash
   clickhousectl cloud org list
   clickhousectl cloud use --org <org-id-or-name>
   ```
3. Inspect roles and request a short-lived browser-approved write key:
   ```bash
   clickhousectl cloud access roles
   clickhousectl cloud access request --perms role:<role-uuid> --purpose "Create and manage ClickHouse Cloud Postgres service"
   ```
   Access requests must be approved by the user in the browser, giving the agent a safe way to ask for write permission. Once approved, the key is active for writes; repeat `cloud access request` if it expires.

**Static API key alternative (headless/CI or console key):** Have the user run `clickhousectl cloud auth login --interactive` in a **separate terminal** (never paste secrets in chat), or set `CLICKHOUSE_CLOUD_API_KEY` and `CLICKHOUSE_CLOUD_API_SECRET`. Then pin the org with `clickhousectl cloud use --org <org-id-or-name>`.

## Step 2: Create a Postgres service

```bash
clickhousectl cloud postgres create \
  --name <service-name> \
  --region us-east-1 \
  --size r6gd.medium \
  --pg-version 18 \
  --wait
```

Run `clickhousectl cloud postgres create --help` for `--provider`, `--ha-type`, `--standby-count`, `--ip-allow`, `--block-public-access`, etc. **Omitting `--ip-allow` allows all addresses on ports 5432 and 6432** — pass `--ip-allow` rules for production.

**`create` returns `password` and `connectionString` only once** — save them to `.env` immediately (gitignore it). `get` never returns credentials (`reset-password` is the only recovery).

Optionally pin the service with `clickhousectl cloud use --postgres <id-or-name>`, or pass `--postgres` explicitly (destructive commands always require `--postgres`).

## Step 3: Connect & apply schema

Fetch the CA cert with `--output` (agents receive JSON on stdout):

```bash
clickhousectl cloud postgres certs get --postgres <id-or-name> --output ca.pem
```

Connect / apply SQL with `psql` (use Docker `postgres:18` if `psql` is not installed):

```bash
psql "host=<host> port=5432 dbname=postgres user=<username> sslmode=verify-full sslrootcert=ca.pem" --command "SELECT version()"
psql "host=<host> port=5432 dbname=postgres user=<username> sslmode=verify-full sslrootcert=ca.pem" --file postgres/tables/schema.sql
```

- Reset lost password (run on primary): `clickhousectl cloud postgres reset-password --postgres <id-or-name> --generate`
- Read-only SQL without `psql` (OAuth only): `clickhousectl cloud postgres query --postgres <id-or-name> --query "SELECT ..."`

## Day-2 operations

Run `clickhousectl cloud postgres <cmd> --help` for full flags.

| Task | Command |
|------|---------|
| Config | `cloud postgres config get\|patch\|replace --postgres <id-or-name>` (`patch --set k=v`, `replace --file config.json`) |
| Restart | `cloud postgres restart --postgres <id-or-name>` |
| Update | `cloud postgres update --postgres <id-or-name> --size <size> [--wait]` (also `--ha-type`, `--standby-count`, `--deletion-protection`, `--new-name`, `--add-ip-allow`, `--remove-ip-allow`) |
| Read replica | `cloud postgres read-replica create --postgres <id-or-name> --name <replica-name> [--wait]` |
| Promote | `cloud postgres promote --postgres <id-or-name> [--wait]` |
| Switchover | `cloud postgres switchover --postgres <id-or-name>` |
| Restore | `cloud postgres restore --postgres <id-or-name> --name <new-name> --restore-target <RFC3339> [--wait]` |
| Backups | `cloud postgres backup list --postgres <id-or-name>` |
| Logs / metrics | `cloud postgres logs\|metrics --postgres <id-or-name> --from-date <RFC3339> --to-date <RFC3339>` |
| Slow queries | `cloud postgres slow-queries list --postgres <id-or-name> --from-date <RFC3339> --to-date <RFC3339>` / `slow-queries get --postgres <id-or-name> --query-id <id> --db-name <db> --db-user <user> --db-operation <op>` |
| Blocking queries | `cloud postgres blocking-queries list --postgres <id-or-name> --from-date <RFC3339> --to-date <RFC3339>` |
| Private endpoint | `cloud postgres private-endpoint create --postgres <id-or-name> [--wait]` |
| Delete | `cloud postgres delete --postgres <id-or-name> [--wait]` |

- Confirm with the user before `delete`, `promote`, or `switchover` (never `delete` unless explicitly requested).
- `restore` and `read-replica create` return no password (they use the source's password).
- `update --ha-type`/`--standby-count`, `restart`, and `switchover` take no `--wait`.
- For performance investigations, use `clickhouse-managed-postgres-rca` if available.
