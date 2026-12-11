# ClickHouse Cloud

Deploy to ClickHouse Cloud with `clickhousectl`. Run `clickhousectl <command> --help` for additional flags.

## 1. Authenticate & pin an organization

Check existing credentials and pins first:

```bash
clickhousectl cloud auth status
clickhousectl cloud use
```

`cloud auth status` always exits `0` — check `write_access` in its output. If verified write credentials and an org pin are already active, skip to Step 2.

If the user does not have a ClickHouse Cloud account yet, have them sign up at https://clickhouse.cloud (or run `clickhousectl cloud auth signup`) before continuing.

### Interactive agent flow (preferred — `cloud access` loop)

1. Sign in via browser if `cloud auth status` shows no valid OAuth session (OAuth is read-only):

   ```bash
   clickhousectl cloud auth login
   ```

2. List organizations and pin one (required — Cloud commands never auto-detect an org):

   ```bash
   clickhousectl cloud org list
   clickhousectl cloud use --org <org-id-or-name>
   ```

3. Inspect roles and request a short-lived browser-approved write key:

   ```bash
   clickhousectl cloud access roles
   clickhousectl cloud access request --perms role:<role-uuid> \
     --purpose "Create and configure ClickHouse Cloud service"
   ```

   Omit `--perms` to let the user pick roles in the browser. The granted role needs permissions to manage services, view API keys, and manage Query API endpoints (e.g. **Admin**). Have the user approve via the browser URL printed to stderr; once approved, the key is active for writes. If it expires later, repeat `cloud access request`.

### Static API key alternative (headless/CI or console key)

Have the user create a key in ClickHouse Cloud Console (Admin role) and run `clickhousectl cloud auth login --interactive` in a **separate terminal** (never paste secrets in chat), or set `CLICKHOUSE_CLOUD_API_KEY` and `CLICKHOUSE_CLOUD_API_SECRET`. Then pin the org with `clickhousectl cloud use --org <org-id-or-name>`.

Verify identity and org access with `clickhousectl cloud auth whoami` if needed.

## 2. Create a service

```bash
clickhousectl cloud clickhouse create --name <service-name> --dotenv .env.admin --wait
```

- Run `clickhousectl cloud clickhouse create --help` for `--provider`, `--region`, `--ip-allow`, and `--deletion-protection`. Omitting `--ip-allow` opens `0.0.0.0/0`.
- `--dotenv .env.admin` saves the one-time `default` password and connection settings to `.env.admin`. Gitignore `.env.admin`; if lost, recover with `clickhousectl cloud clickhouse reset-password --clickhouse <id-or-name>`.
- Optionally pin the service with `clickhousectl cloud use --clickhouse <service-name>`, or pass `--clickhouse <service-name>` on each command (destructive commands always require `--clickhouse` explicitly).

## 3. Migrate schemas & verify

Apply each SQL file one statement per call (tables before materialized views; see `--help` for `--database` and `--format`):

```bash
clickhousectl cloud clickhouse query --clickhouse <service-name> \
  --queries-file clickhouse/tables/<table>.sql
```

Verify tables and columns:

```bash
clickhousectl cloud clickhouse query --clickhouse <service-name> --query "SHOW TABLES"
clickhousectl cloud clickhouse query --clickhouse <service-name> --query "DESCRIBE TABLE <table-name>"
```

Users can run `clickhousectl cloud clickhouse client --clickhouse <service-name>` themselves for interactive SQL; agents should use `query`.

## 4. Create a dedicated application user

Don't use `default` in application code. Write host, ports, and TLS settings to `.env` (gitignore `.env`):

```bash
clickhousectl cloud clickhouse dotenv --clickhouse <service-name>
```

Generate a strong password, persist `CLICKHOUSE_USER=app_user` and `CLICKHOUSE_PASSWORD` to `.env`, then create the user with least-privilege grants (run in the same shell so `$PASSWORD` stays set):

```bash
PASSWORD=$(openssl rand -base64 32)
grep -v -e '^CLICKHOUSE_USER=' -e '^CLICKHOUSE_PASSWORD=' .env > .env.tmp && mv .env.tmp .env
printf 'CLICKHOUSE_USER=app_user\nCLICKHOUSE_PASSWORD=%s\n' "$PASSWORD" >> .env

clickhousectl cloud clickhouse query --clickhouse <service-name> --query \
  "CREATE USER app_user IDENTIFIED BY '$PASSWORD'"
clickhousectl cloud clickhouse query --clickhouse <service-name> --query \
  "GRANT SELECT, INSERT ON <database>.* TO app_user"
clickhousectl cloud clickhouse query --clickhouse <service-name> --query \
  "SHOW GRANTS FOR app_user"
```

Adjust grants to match the app (e.g. drop `INSERT` for read-only, or scope to `<database>.<table>`). The application can now connect using `.env`.
