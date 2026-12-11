# Local ClickHouse for development

Run `clickhousectl <command> --help` for additional flags.

## 1. Install ClickHouse

```bash
clickhousectl local use latest
```

Installs the latest ClickHouse, sets it as the default for `clickhousectl local`, and puts `clickhouse` on `PATH` (also accepts `lts` or a specific version like `26.4`).

## 2. Initialize the project (optional)

From the project root:

```bash
clickhousectl local init
```

Idempotently creates `clickhouse/` (`config.d/`, `tables/`, `materialized_views/`, `queries/`, `seed/`, `udfs/`). Skip if the project already has its own SQL directory layout.

## 3. Start a local server

```bash
clickhousectl local clickhouse start <name>
clickhousectl local status
```

Starts a ClickHouse server in the background (`<name>` is optional; defaults to `default`). `local status` shows running instances and their exposed ports.

## 4. Create schema, seed, and verify

Write one `CREATE TABLE` file per table in `clickhouse/tables/` (consult `clickhouse-best-practices` if available for `ORDER BY`, types, and partitioning):

```sql
-- clickhouse/tables/events.sql
CREATE TABLE IF NOT EXISTS events (
    timestamp DateTime,
    user_id UInt32,
    event_type LowCardinality(String),
    properties String
)
ENGINE = MergeTree()
ORDER BY (event_type, timestamp)
```

Apply tables, optional seed files in `clickhouse/seed/`, and verify with `--query`:

```bash
clickhousectl local client <name> --queries-file clickhouse/tables/events.sql
clickhousectl local client <name> --queries-file clickhouse/seed/events.sql   # optional
clickhousectl local client <name> --query "SHOW TABLES"
clickhousectl local client <name> --query "SELECT count() FROM events"
```

## 5. Wire up the application

From the project root:

```bash
clickhousectl local clickhouse dotenv <name>
```

Writes `CLICKHOUSE_HOST`, `CLICKHOUSE_PORT`, and `CLICKHOUSE_HTTP_PORT` to `.env` (use `--help` for `--local`, `--user`, `--password`, `--database`). Ensure `.env` is gitignored, then read those variables from the app.

## 6. Lifecycle & production

```bash
clickhousectl local clickhouse list
clickhousectl local clickhouse stop <name>
clickhousectl local clickhouse remove <name>   # stopped servers only; deletes data
```

`stop` preserves data; `remove` is irreversible — confirm with the user before removing a server.

Ready for production? Read [cloud.md](cloud.md).
