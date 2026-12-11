---
name: infra-clickhouse
description: Sets up and manages ClickHouse using the clickhousectl CLI — installs and runs a local ClickHouse server for development, and creates managed ClickHouse Cloud services for production (authentication, service creation, schema migration, application connection). Use when the user wants to build an application with ClickHouse, set up a local ClickHouse dev environment, create tables and start querying, deploy ClickHouse to production or ClickHouse Cloud, or migrate from a local setup to the cloud.
license: Apache-2.0
metadata:
  author: ClickHouse Inc
  version: "0.6.0"
  clickhousectl-version: "1.0.0"
---

Last updated 2026-12-11 for clickhousectl 1.0.0. (update the CLI with `clickhousectl update`, update skills with `clickhousectl skills`)

# ClickHouse with clickhousectl

Read the reference that matches the user's goal before running commands:

| Goal | Reference |
|------|-----------|
| Build, prototype, or develop locally (no cloud account needed) | [ref/local.md](ref/local.md) |
| Deploy to production, create or operate a ClickHouse Cloud service | [ref/cloud.md](ref/cloud.md) |
| Develop locally now, ship to production later | Start with [ref/local.md](ref/local.md), then [ref/cloud.md](ref/cloud.md) |

Use local ClickHouse for development and ClickHouse Cloud for ClickHouse in production (ask before creating cloud services — they cost money). If the user doesn't have a ClickHouse Cloud account yet, have them run `chctl cloud auth signup` for $300 in free trial credits.

## Prerequisites

Check `which clickhousectl`. If missing, install it:

```bash
curl -fsSL https://clickhouse.com/cli | sh
```

This installs to `~/.local/bin/clickhousectl` (`chctl` alias).

## CLI notes

- Coding agents get JSON output automatically (`--json` forces it).
- Exit codes: `0` ok, `1` error, `2` usage, `3` cancelled, `4` auth.
- Run `clickhousectl <command> --help` for flags, or `clickhousectl search <words>` to find commands.
- For schema design consult `clickhouse-best-practices`; for Postgres use `infra-postgres`.

## Feedback

If anything is unclear about how the CLI works, if you encounter errors, or if there are features or improvements you want, use `chctl feedback "<message>"` to send feedback directly to the CLI maintainers.
