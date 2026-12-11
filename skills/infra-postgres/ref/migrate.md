# Migrate an existing Postgres to ClickHouse Cloud Postgres

Move a database from Neon, Supabase, RDS, Aurora, Cloud SQL, or self-hosted Postgres into ClickHouse Cloud Postgres with `pg_dump` and `pg_restore`.

**Do not use ClickPipes.** `clickhousectl cloud clickpipe create postgres` replicates into *ClickHouse* for analytics; it cannot target Postgres.

`pg_dump`/`pg_restore` is a one-shot copy — writes after the dump starts are not migrated. Confirm with the user that writes can be paused (or the source is not in production) first.

## Step 1: Inspect the source

Use a **direct** (non-pooled) URL — transaction poolers (PgBouncer, Supavisor) can break `pg_dump`.

- Neon: `neonctl connection-string <branch> --project-id <id> --database-name <db>` (non-pooled; pooled host has `-pooler`)
- Supabase: "Direct connection" string, not the pooler
- Others: provider's primary endpoint

Save it in `.env` as `SOURCE_URL` and inspect:

```bash
psql "$SOURCE_URL" -c "SHOW server_version;"
psql "$SOURCE_URL" -c "SELECT pg_size_pretty(pg_database_size(current_database()));"
psql "$SOURCE_URL" -c "SELECT extname, extversion FROM pg_extension ORDER BY 1;"
psql "$SOURCE_URL" -c "\dn"
```

## Step 2: Create the target

Follow [cloud.md](cloud.md) Steps 1–2 with `--pg-version` >= source major version, closest region, and `--wait`:

```bash
clickhousectl cloud postgres create --name <service-name> --region <region> --size <size> --pg-version <major> --wait
```

Save the one-time `connectionString` to `.env` as `TARGET_URL` immediately (`postgres` user/db, `sslmode=require`). Check extension availability:

```bash
psql "$TARGET_URL" -c "SELECT name, default_version FROM pg_available_extensions WHERE name IN ('<ext1>', '<ext2>');"
```

Exclude provider-specific extensions in Step 4. If an application-required extension is missing, stop and tell the user.

## Step 3: Check client versions

`pg_dump` must be the **same or newer** major version than the source:

```bash
pg_dump --version && pg_restore --version
```

If older, run via Docker: `docker run --rm -v "$PWD:/work" -w /work postgres:18 pg_dump ...`.

## Step 4: Dump the source

```bash
pg_dump "$SOURCE_URL" --format directory --jobs 4 --no-owner --no-privileges --file dump
```

- `--format directory` + `--jobs` dumps tables in parallel (`dump/` must not exist).
- `--no-owner --no-privileges` drops source roles/grants (e.g. `neon_superuser`, Supabase `authenticated`) absent on the target.
- Exclude provider-managed objects: `--exclude-schema neon_auth` (Neon Auth) and `--exclude-extension <name>` (pg_dump 17+) for provider-specific extensions from Step 2.

## Step 5: Restore into the target

Create the database and build `TARGET_DB_URL` by swapping only the database path segment (the username is also `postgres`, so a plain `/postgres` replacement breaks the URL):

```bash
psql "$TARGET_URL" -c "CREATE DATABASE <db>;"
TARGET_DB_URL=$(sed -E 's#(:[0-9]+)/postgres([?]|$)#\1/<db>\2#' <<<"$TARGET_URL")
pg_restore --dbname "$TARGET_DB_URL" --jobs 4 --no-owner --no-privileges dump
```

`pg_restore` continues past errors and prints `errors ignored on restore: N`; explain any non-zero count to the user before continuing. Refresh planner statistics:

```bash
psql "$TARGET_DB_URL" -c "ANALYZE;"
```

## Step 6: Validate

Run on both source and target and diff exact row counts:

```sql
SELECT table_schema, table_name,
       (xpath('/row/c/text()',
              query_to_xml(format('SELECT count(*) AS c FROM %I.%I', table_schema, table_name),
                           false, true, '')))[1]::text::bigint AS row_count
FROM information_schema.tables
WHERE table_type = 'BASE TABLE' AND table_schema NOT IN ('pg_catalog', 'information_schema')
ORDER BY 1, 2;
```

Only excluded schemas (e.g. `neon_auth`) may differ. Also compare `\di`, `\dv`, and `\ds`.

## Step 7: Cut over

1. Recreate app roles (`CREATE ROLE ... LOGIN PASSWORD ...` + grants) — `pg_dump` does not migrate roles.
2. Point the app's `DATABASE_URL` at the target and restart it.
3. Keep the source running until confirmed healthy; never delete the source unless explicitly asked.

## What is not migrated

Roles/memberships, grants, replication slots/publications, server config, and planner stats. Apply runtime config with `clickhousectl cloud postgres config patch --postgres <id-or-name>` (see [cloud.md](cloud.md)).
