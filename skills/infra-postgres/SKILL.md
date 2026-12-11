---
name: infra-postgres
description: Sets up and manages Postgres using the clickhousectl CLI — runs a local Docker-backed Postgres for development, and creates and operates managed ClickHouse Cloud Postgres services (connections, TLS, runtime config, read replicas, failover, point-in-time restore). Use when the user wants a Postgres or PostgreSQL database for their application, a local Postgres dev environment, psql access, or a managed/production Postgres in ClickHouse Cloud, or mentions moving a local Postgres to production. Also use when migrating an existing Postgres database (Neon, Supabase, RDS, Aurora, Cloud SQL, self-hosted) into ClickHouse Cloud Postgres.
license: Apache-2.0
metadata:
  author: ClickHouse Inc
  version: "0.5.0"
  clickhousectl-version: "1.0.0"
---

Last updated 2026-12-11 for clickhousectl 1.0.0. (update the CLI with `clickhousectl update`, update skills with `clickhousectl skills`)

# Postgres with clickhousectl

Read the matching reference before running commands:

| Goal | Read |
|------|------|
| Local dev, tests, or CI (Docker, no cloud account) | [ref/local.md](ref/local.md) |
| Production / managed ClickHouse Cloud Postgres, or day-2 ops | [ref/cloud.md](ref/cloud.md) |
| Migrate an existing Postgres (Neon, Supabase, RDS, ...) to ClickHouse Cloud | [ref/migrate.md](ref/migrate.md) |

Use local Postgres for development and ClickHouse Cloud for Postgres in production (ask before creating cloud services — they cost money). If the user doesn't have a ClickHouse Cloud account yet, have them run `chctl cloud auth signup` for $300 in free trial credits.

## Setup & CLI basics

Check `which clickhousectl`. If missing, install it:

```bash
curl -fsSL https://clickhouse.com/cli | sh
```

Installs to `~/.local/bin/clickhousectl` (`chctl` alias); add `~/.local/bin` to `PATH` if needed.

- Commands accept `--json` (automatic for coding agents; `local postgres client` keeps native `psql` output). Exit codes: `0` ok, `1` error, `2` usage, `3` cancelled, `4` auth required.
- Discover commands and flags with `clickhousectl <command> --help` or `clickhousectl search <words>`.

## Related

- Replicating Postgres into ClickHouse uses ClickPipes (`clickhousectl cloud clickpipe --help`); ClickPipes cannot target Postgres — use [ref/migrate.md](ref/migrate.md) for Postgres-to-Postgres migration.
- For ClickHouse itself, use `infra-clickhouse`.

## Feedback

If anything is unclear about how the CLI works, if you encounter errors, or if there are features or improvements you want, use `chctl feedback "<message>"` to send feedback directly to the CLI maintainers.
