# ClickHouse Cloud

Deploying to ClickHouse Cloud with `clickhousectl`: account setup, CLI authentication, service creation, schema migration, and connecting the application. Follow these steps in order.

## Step 1: Sign up for ClickHouse Cloud

Before using any cloud commands, the user needs a ClickHouse Cloud account.

**Ask the user:** "Do you already have a ClickHouse Cloud account?"

**If they do not have an account**, explain:

> ClickHouse Cloud is a fully managed service that runs ClickHouse for you — no infrastructure to maintain, automatic scaling, backups, and upgrades included. There's a free trial so you can get started without a credit card.
>
> To create an account, go to: **https://clickhouse.cloud** (or run `clickhousectl cloud auth signup`, which opens the sign-up page in your browser).
>
> Sign up with your email, Google, or GitHub account. Once you're in the console, let me know and we'll continue with the next step.

**Wait for the user to confirm** they have signed up or already have an account before proceeding.

## Step 2: Authenticate the CLI

First check existing credentials and project pins before prompting the user:

```bash
clickhousectl cloud auth status
clickhousectl cloud use
```

`auth status` always exits `0` — read its output (`active`, `summary`, and `write_access`). If verified API-key write access and an organization pin are already in place, skip to Step 3.

Browser OAuth (`clickhousectl cloud auth login`) is **read-only**, and API-key-only routes (such as `cloud clickstack`) reject OAuth with exit `4` before sending a request. Write operations — creating services, binding Query API endpoints, creating SQL users — require an API key with the needed permissions (check `<command> --help` for exact permission requirements).

Obtain write credentials using one of the two paths below:

### Option 1: Short-lived scoped key via OAuth (`cloud access`, preferred for interactive agents)

1. If `cloud auth status` shows no valid OAuth login, have the user sign in via browser:

   ```bash
   clickhousectl cloud auth login
   ```

2. List organizations and pin the project's organization (required before requesting access or running org-scoped commands):

   ```bash
   clickhousectl cloud org list
   clickhousectl cloud use --org <org-id-or-name>
   ```

3. Inspect assignable roles (`--policies` prints full policies; default output is sorted by fewest write permissions first), then request browser approval for a short-lived scoped key saved directly to `.clickhouse/credentials.json` (no secret ever touches chat or shell history):

   ```bash
   clickhousectl cloud access roles
   clickhousectl cloud access request --purpose "Create and configure ClickHouse Cloud service"
   # Or propose specific roles from `cloud access roles`:
   clickhousectl cloud access request --perms role:<role-uuid> --purpose "Create and configure ClickHouse Cloud service"
   ```

- `cloud access` always uses OAuth (ignoring saved API keys) and honours `--org` or the `cloud use` org pin.
- The approval URL prints to stderr even in JSON mode; the browser must run on the same machine. Default local wait is `120` s (`--timeout-seconds`), capped by the server's 10-minute pending deadline.
- On first use, `cloud clickhouse query` binds the active API key to the service's Query API endpoint, so the granted role(s) need permissions to create/manage services, view API keys, and manage query endpoints (for example, the **Admin** role).
- When a granted key expires, Cloud commands exit `4` before sending a request — re-request a key with `cloud access request`.

### Option 2: Static API key (headless/CI or console key)

If browser approval is unavailable or the user prefers a static key, guide them to create one in ClickHouse Cloud Console:

> 1. Click the **gear icon** (Settings) in the left sidebar → **API Keys** → **Create API Key**
> 2. Name it (e.g., "clickhousectl") and select the **Admin** role (needed so `cloud clickhouse query` can bind the key to the service's Query API endpoint on first use, which requires viewing API keys and managing query endpoints)
> 3. Click **Generate API Key** and copy both the **Key ID** and **Key Secret** (the secret is shown once)

Ask the user to open a **separate terminal in the same working directory** and run:

```bash
clickhousectl cloud auth login --interactive
```

This keeps the secret out of chat and shell history. For CI or headless setups, set `CLICKHOUSE_CLOUD_API_KEY` and `CLICKHOUSE_CLOUD_API_SECRET` in the environment or a git-ignored `.env`. A rejected saved key (HTTP 401) exits `4` without falling back to OAuth (replace it or clear it with `clickhousectl cloud auth logout --api-keys`).

### Verify authentication

```bash
clickhousectl cloud auth status
clickhousectl cloud auth whoami
```

`auth status` reports the active source, `summary`, and `write_access` (always exits `0`, so read its output). `auth whoami` confirms identity and organizations, exiting `4` if credentials are rejected.

### Pin the project's organization (required)

**Cloud commands never auto-detect an organization, even when credentials reach only one.** Without `--org` or a pin, commands exit `2` before sending a request.

Run `clickhousectl cloud org list`, ask the user which organization to use if there are several, and pin it from the project directory (skip if already pinned above):

```bash
clickhousectl cloud use --org <org-id-or-name>
```

Pins are saved to the git-ignored `.clickhouse/context.json` in the project root. Project discovery walks up to the nearest eligible `.clickhouse/` directory and refuses `$HOME` — run `clickhousectl local init` in the project directory first if needed to isolate pins from an enclosing directory.

- Once a ClickHouse service exists, you can also pin it with `clickhousectl cloud use --clickhouse <id-or-name>`.
- `clickhousectl cloud use` shows active pins; `clickhousectl cloud use --clear [org|clickhouse|postgres]` clears one slot (or everything when omitted).
- Explicit `--org` or `--clickhouse` flags override pins for that single command.
- Destructive and disruptive commands (`clickhouse delete`, `stop`, `reset-password`, `query-endpoint delete`, `scaling-schedule delete`, `upgrade-window delete`, `backup bucket delete`) **ignore the service pin** and always require `--clickhouse <id-or-name>` explicitly.

## Step 3: Create a cloud service

Create a new ClickHouse Cloud service and wait until it is running:

```bash
clickhousectl cloud clickhouse create --name <service-name> --dotenv .env.admin --wait
```

The defaults are `--provider aws --region us-east-1`; pass `--provider` (`aws`, `gcp`, `azure`) and `--region` to choose another location. Omitting `--ip-allow` opens the service to all addresses (`0.0.0.0/0`) — for production, pass `--ip-allow <IP_OR_CIDR>` (repeatable) for each address range that needs access, and consider `--deletion-protection`, which makes `delete` fail until it is turned off with `clickhousectl cloud clickhouse update --clickhouse <id-or-name> --deletion-protection false`.

The `default` user's password is returned **only once**. `--dotenv .env.admin` writes it to that file with the connection settings (`CLICKHOUSE_HOST`, `CLICKHOUSE_PORT`, `CLICKHOUSE_HTTP_PORT`, `CLICKHOUSE_USER=default`, `CLICKHOUSE_PASSWORD`, `CLICKHOUSE_SECURE`) **before waiting begins** instead of printing it. Keeping admin credentials in their own file stops them being mixed up with the application's user in Step 6 — make sure `.env.admin` is gitignored. If the password is lost, `clickhousectl cloud clickhouse reset-password --clickhouse <id-or-name>` issues a new one.

`--wait` blocks until `state` is `running` (bounded by `--wait-timeout`, default `600` s; emits NDJSON progress on stderr in JSON mode). If `--wait` is omitted or times out (exit `1`, error code `timeout`), stdout still holds the accepted object with `next` so you can poll until `state` is `running`:

```bash
clickhousectl cloud clickhouse get --clickhouse <id-or-name>
```

You can pin the new service with `clickhousectl cloud use --clickhouse <service-name>` so later non-destructive commands omit `--clickhouse`, or pass `--clickhouse <service-name>` explicitly on each command (passing it explicitly keeps commands self-contained, as shown below).

## Step 4: Migrate schemas

If the user has local table definitions (e.g., from the local workflow in [local.md](local.md)), migrate them to the cloud service.

Use `cloud clickhouse query` to run SQL against the cloud service over HTTP, selecting the service with `--clickhouse <service-name>` (accepts ID or exact name). Each call runs **one SQL statement**: `--query` takes one statement, and a `--queries-file` must contain exactly one. Split files with several statements before applying them.

**Read the local schema files** from `clickhouse/tables/` and apply each one to the cloud service:

```bash
clickhousectl cloud clickhouse query --clickhouse <service-name> \
  --queries-file clickhouse/tables/<table>.sql
```

Apply them in dependency order — tables referenced by materialized views should be created first.

**Also apply materialized views** if they exist:

```bash
clickhousectl cloud clickhouse query --clickhouse <service-name> \
  --queries-file clickhouse/materialized_views/<view>.sql
```

To target a specific database, pass `--database <name>`; to choose the output format, pass `--format` (e.g. `JSONEachRow`; overrides agent auto-JSON and conflicts with `--json`). A query that times out is not retried — check whether the statement took effect before re-running it.

For an interactive SQL session, the user can run `clickhousectl cloud clickhouse client --clickhouse <service-name>` themselves: it opens clickhouse-client signed in as their Cloud user through a browser, so it needs a person and ClickHouse 25.12+ installed locally. Agents should use `cloud clickhouse query`.

## Step 5: Verify the deployment

Connect to the cloud service and confirm tables exist:

```bash
clickhousectl cloud clickhouse query --clickhouse <service-name> --query "SHOW TABLES"
```

Run a test query to confirm the schema is correct:

```bash
clickhousectl cloud clickhouse query --clickhouse <service-name> --query "DESCRIBE TABLE <table-name>"
```

## Step 6: Create a dedicated user for the application

The `default` user has full admin rights and should not be used by the application. Create a dedicated user scoped to the schema deployed in Step 4.

First write the service's connection settings to the application's `.env`. `dotenv` never writes a password, and it sets `CLICKHOUSE_USER=default`, which the next step replaces:

```bash
clickhousectl cloud clickhouse dotenv --clickhouse <service-name>
```

This writes `CLICKHOUSE_HOST`, `CLICKHOUSE_PORT` (native TLS), `CLICKHOUSE_HTTP_PORT` (HTTPS), `CLICKHOUSE_USER` and `CLICKHOUSE_SECURE`, replacing only those keys in an existing file (`--local` writes `.env.local` instead). Make sure the file is gitignored.

Generate a strong random password and write the app user's credentials to `.env` **before** creating the user, so the password is persisted even if a subsequent step fails. Run the rest of this step in the same shell so `$PASSWORD` stays set:

```bash
PASSWORD=$(openssl rand -base64 32)
grep -v -e '^CLICKHOUSE_USER=' -e '^CLICKHOUSE_PASSWORD=' .env > .env.tmp && mv .env.tmp .env
printf 'CLICKHOUSE_USER=app_user\nCLICKHOUSE_PASSWORD=%s\n' "$PASSWORD" >> .env
```

Then create the user and grant the minimum permissions the app needs. Replace `<database>` with the database the schema lives in (often `default`):

```bash
clickhousectl cloud clickhouse query --clickhouse <service-name> --query \
  "CREATE USER app_user IDENTIFIED BY '$PASSWORD'"

clickhousectl cloud clickhouse query --clickhouse <service-name> --query \
  "GRANT SELECT, INSERT ON <database>.* TO app_user"
```

Adjust the grants to fit the app:

- Read-only app → drop `INSERT`
- Needs to create/drop its own tables → also grant `CREATE TABLE, DROP TABLE` on the database (but prefer running migrations as the admin user instead)
- Multiple databases → repeat the `GRANT` per database, or scope per table with `ON <database>.<table>`

Verify the user exists and has the expected grants:

```bash
clickhousectl cloud clickhouse query --clickhouse <service-name> --query "SHOW GRANTS FOR app_user"
```

ClickHouse cannot reveal the password later, so if `.env` is lost, the user must reset the password via `ALTER USER app_user IDENTIFIED BY '<new>'`.

---

The application can now use the credentials in `.env` to connect to ClickHouse Cloud.
