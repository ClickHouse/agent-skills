# Schema Advisor skill

See [SKILL.md](SKILL.md) for the API workflow. Shell examples require Python 3.9+
and `jq`. The HTTP helper uses only the Python standard library.

## Local validation

From the repository root:

```bash
python3 -m unittest discover -s skills/clickhouse-schema-advisor/tests -v
```

The tests use a localhost HTTP server with fake credentials. They cover returned
IDs and response scope, stale-response invalidation, HTTP errors, bounded read
retries, uncertain write outcomes, and redirects. They also execute the skill's
apply, materialize, and cleanup examples to check that submission uses the saved
SQL and stops on a conflict without silently fetching or applying new SQL.

These checks validate workflow mechanics, not recommendation quality, query
performance, or compatibility with a live Schema Advisor service. No Cloud
credentials or service are needed.
