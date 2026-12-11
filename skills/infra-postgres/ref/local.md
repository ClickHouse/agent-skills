# Local Postgres for development

Local Postgres instances are Docker containers managed by `clickhousectl`.

## Step 1: Verify Docker is running

```bash
docker info >/dev/null 2>&1 && echo ok || echo "Docker is not running"
```

If Docker is not running, ask the user to start Docker Desktop (or the Docker daemon) first.

## Step 2: Start an instance

```bash
clickhousectl local postgres start --json
```

Defaults: name `default`, Postgres 18, port `5432`, user `postgres`, database `postgres`, and a generated password (printed only on first `start`; re-read via `dotenv`). If `5432` is taken, a free port is auto-assigned — **always read the actual `port` and `password` from the JSON output**:

```json
{
  "name": "default",
  "port": 5433,
  "user": "postgres",
  "password": "n2efVm0c4nL5dstCyIFxqTSa",
  "database": "postgres"
}
```

Run `clickhousectl local postgres start --help` for options (`<name>`, `--version`, `--port`, `--user`, `--password`, `--database`, `-e`). Starting a stopped instance resumes it with its stored settings and data.

## Step 3: Run SQL

`clickhousectl local postgres client` wraps `psql` with the instance's port and credentials — no host `psql` is required (falls back to the container's `psql`). Run `clickhousectl local init` to scaffold a `postgres/` SQL layout unless the project already has one.

```bash
clickhousectl local postgres client default --query "SELECT version()"
clickhousectl local postgres client default --queries-file postgres/tables/schema.sql
clickhousectl local postgres client default   # interactive psql (blocks terminal; only if user asks)
```

Extra `psql` flags pass through after `--`. Output stays in native `psql` format.

## Step 4: Wire up the application

With the instance running, write `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `POSTGRES_DATABASE` to `.env.local` (or `.env` without `--local`):

```bash
clickhousectl local postgres dotenv default --local
```

Make sure `.env.local` is gitignored, then read those variables from the app.

## Lifecycle

```bash
clickhousectl local postgres list            # Postgres instances in this project
clickhousectl local status                   # ClickHouse and Postgres together
clickhousectl local postgres stop <name>
clickhousectl local postgres stop-all
clickhousectl local postgres remove <name>   # stopped instances only; deletes data
```

`stop` preserves data for a later `start`; `remove` is irreversible — confirm with the user before removing an instance with data they care about. Run `clickhousectl local postgres <cmd> --help` for extra flags (e.g. `-v <version>`).

## Going to production

When ready for managed Postgres in ClickHouse Cloud, read [cloud.md](cloud.md).
