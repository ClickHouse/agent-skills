import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("sa_http", ROOT / "scripts/sa_http.py")
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.reply()

    def do_POST(self):
        self.reply()

    def do_PATCH(self):
        self.reply()

    def reply(self):
        size = int(self.headers.get("Content-Length", 0))
        self.server.calls.append(
            {
                "method": self.command,
                "path": self.path,
                "body": self.rfile.read(size).decode(),
            }
        )
        item = self.server.responses.pop(0)
        if item.get("drop"):
            self.connection.close()
            return
        self.send_response(item["status"])
        for k, v in item.get("headers", {}).items():
            self.send_header(k, v)
        self.end_headers()
        body = item.get("body", {"result": {"planId": "opaque-plan-17"}})
        self.wfile.write((body if isinstance(body, str) else json.dumps(body)).encode())


class Tests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.responses = []
        self.server.calls = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = (
            "http://127.0.0.1:" + str(self.server.server_port) + "/schemaAdvisor"
        )
        self.now = 1000000000
        self.waits = []

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def sleep(self, n):
        self.waits.append(n)
        self.now += n

    def call(self, method="GET", path="/plans/p", data=None):
        with contextlib.redirect_stderr(io.StringIO()):
            return client.request(
                self.base,
                "fake-id",
                "fake-secret",
                method,
                path,
                data,
                clock=lambda: self.now,
                sleep=self.sleep,
            )

    def test_successful_creation_preserves_returned_id(self):
        self.server.responses = [
            {"status": 202, "body": {"result": {"planId": "opaque-plan-17"}}}
        ]
        body, status = self.call(
            "POST", "/plans", '{"table":"events","prompt":"index"}'
        )
        self.assertEqual(status, 202)
        self.assertEqual(body["result"]["planId"], "opaque-plan-17")

    def test_get_429_respects_header_and_recovers(self):
        self.server.responses = [
            {
                "status": 429,
                "headers": {"Retry-After": "17"},
                "body": {"error": "rate", "requestId": "r429"},
            },
            {"status": 200},
        ]
        self.call()
        self.assertEqual(self.waits, [17])
        self.assertEqual(len(self.server.calls), 2)

    def test_retry_after_http_date(self):
        self.assertEqual(
            client.retry_delay("Sun, 09 Sep 2001 01:46:57 GMT", 1000000000), 17
        )

    def test_wait_exceeding_budget_stops(self):
        self.server.responses = [
            {
                "status": 429,
                "headers": {"Retry-After": "300"},
                "body": {"error": "rate", "requestId": "r429"},
            }
        ]
        with self.assertRaisesRegex(client.RequestError, "r429"):
            self.call()
        self.assertEqual(len(self.server.calls), 1)
        self.assertEqual(self.waits, [])

    def test_get_transient_errors_are_bounded(self):
        self.server.responses = [
            {"status": 503, "body": {"error": "busy", "requestId": "r503"}}
        ] * 3
        with self.assertRaisesRegex(client.RequestError, "r503"):
            self.call()
        self.assertEqual(len(self.server.calls), 3)
        self.assertEqual(self.waits, [5, 5])

    def test_post_403_preserves_error_and_does_not_retry(self):
        self.server.responses = [
            {
                "status": 403,
                "body": {
                    "error": "Missing permission",
                    "code": "ACCESS_DENIED",
                    "requestId": "r403",
                },
            }
        ]
        with self.assertRaisesRegex(client.RequestError, "r403"):
            self.call("POST", "/plans/p/benchmarks", '{"target":"ephemeral"}')
        self.assertEqual(len(self.server.calls), 1)

    def test_get_403_does_not_retry(self):
        self.server.responses = [
            {"status": 403, "body": {"error": "Forbidden", "requestId": "r403"}}
        ]
        with self.assertRaisesRegex(client.RequestError, "r403"):
            self.call()
        self.assertEqual(len(self.server.calls), 1)

    def test_write_429_reports_delay_without_retry(self):
        self.server.responses = [
            {
                "status": 429,
                "headers": {"Retry-After": "17"},
                "body": {"error": "rate", "requestId": "r429"},
            }
        ]
        with self.assertRaisesRegex(client.RequestError, "Retry-After: 17"):
            self.call("POST", "/plans", "{}")
        self.assertEqual(len(self.server.calls), 1)

    def test_write_5xx_requires_reconciliation(self):
        self.server.responses = [
            {"status": 503, "body": {"error": "busy", "requestId": "r503"}}
        ]
        with self.assertRaisesRegex(client.RequestError, "Outcome may be unknown"):
            self.call("PATCH", "/plans/p/finalization/status", '{"command":"apply"}')
        self.assertEqual(len(self.server.calls), 1)

    def test_lost_write_response_not_retried(self):
        self.server.responses = [{"drop": True}]
        with self.assertRaisesRegex(client.RequestError, "Outcome may be unknown"):
            self.call("PATCH", "/plans/p/finalization/status", '{"command":"apply"}')
        self.assertEqual(len(self.server.calls), 1)

    def test_malformed_success_not_used_as_result(self):
        self.server.responses = [{"status": 200, "body": "not-json"}]
        with self.assertRaisesRegex(client.RequestError, "valid result envelope"):
            self.call()

    def test_error_envelope_even_on_200_is_failure(self):
        self.server.responses = [
            {"status": 200, "body": {"error": "Unexpected failure", "result": None}}
        ]
        with self.assertRaises(client.RequestError):
            self.call()

    def test_redirect_does_not_forward_auth(self):
        self.server.responses = [
            {"status": 302, "headers": {"Location": self.base + "/other"}}
        ]
        with self.assertRaisesRegex(client.RequestError, "HTTP 302"):
            self.call()
        self.assertEqual(len(self.server.calls), 1)

    def test_response_scope_and_missing_ids(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "response.json"
            snapshot = {
                "base": self.base,
                "path": "/plans/p/benchmarks",
                "status": 202,
                "body": {
                    "result": {"benchmarkId": "6225cf3a-95e7-4f3e-88e0-47e526d37602"}
                },
            }
            client.save_snapshot(f, snapshot)
            self.assertEqual(
                client.saved_id(f, "benchmarkId", self.base, "/plans/p/benchmarks"),
                snapshot["body"]["result"]["benchmarkId"],
            )
            with self.assertRaises(client.RequestError):
                client.saved_id(f, "benchmarkId", self.base, "/plans/other/benchmarks")
            with self.assertRaises(client.RequestError):
                client.saved_id(
                    f, "benchmarkId", self.base + "/other", "/plans/p/benchmarks"
                )
            for value in [None, "", "null", 42, {}]:
                snapshot["body"]["result"]["benchmarkId"] = value
                client.save_snapshot(f, snapshot)
                with self.assertRaises(client.RequestError):
                    client.saved_id(f, "benchmarkId", self.base, "/plans/p/benchmarks")

    def test_error_snapshot_cannot_supply_id(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "response.json"
            client.save_snapshot(
                f,
                {
                    "base": self.base,
                    "path": "/plans",
                    "status": 403,
                    "body": {"result": {"planId": "misleading"}},
                },
            )
            with self.assertRaises(client.RequestError):
                client.saved_id(f, "planId", self.base, "/plans")

    def test_failed_creation_invalidates_stale_snapshot(self):
        self.server.responses = [
            {
                "status": 403,
                "body": {"error": "Forbidden", "requestId": "stale-test-403"},
            }
        ]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "created.json"
            f.write_text('{"body":{"result":{"planId":"old-plan"}}}')
            env = {
                **os.environ,
                "SA": self.base,
                "KEY_ID": "fake-id",
                "KEY_SECRET": "fake-secret",
            }
            r = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts/sa_http.py"),
                    "request",
                    "POST",
                    "/plans",
                    "--data",
                    "{}",
                    "--save",
                    str(f),
                ],
                check=False,
                env=env,
                text=True,
                capture_output=True,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertFalse(f.exists())
            self.assertEqual(r.stdout, "")
            self.assertIn("stale-test-403", r.stderr)
            self.assertNotIn("fake-secret", r.stderr)

    def test_failed_read_stops_before_apply(self):
        self.server.responses = [
            {
                "status": 403,
                "body": {"error": "Forbidden", "requestId": "final-read-403"},
            }
        ]
        env = {
            **os.environ,
            "SA": self.base,
            "KEY_ID": "fake-id",
            "KEY_SECRET": "fake-secret",
            "SA_CLIENT": str(ROOT / "scripts/sa_http.py"),
            "PYTHON": sys.executable,
        }
        script = 'FINAL=$("$PYTHON" "$SA_CLIENT" request GET /plans/p/finalization) || exit 1\n"$PYTHON" "$SA_CLIENT" request PATCH /plans/p/finalization/status --data \'{"command":"apply"}\''
        r = subprocess.run(
            ["/bin/bash", "-c", script],
            check=False,
            env=env,
            text=True,
            capture_output=True,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(len(self.server.calls), 1)
        self.assertIn("final-read-403", r.stderr)

    def test_approved_sql_examples_preserve_snapshot_and_stop_on_conflict(self):
        skill = (ROOT / "SKILL.md").read_text()
        blocks = re.findall(r"```bash\n(.*?)```", skill, re.DOTALL)
        for command, field, filename in [
            ("apply", "applySql", "finalization"),
            ("materialize", "materializeSql", "materialization"),
            ("cleanup", "cleanupSql", "cleanup"),
        ]:
            with (
                self.subTest(command=command),
                tempfile.TemporaryDirectory() as directory,
            ):
                approved = (
                    "ALTER TABLE events ADD COLUMN note String DEFAULT 'approved';\n"
                )
                self.server.calls = []
                self.server.responses = [
                    {
                        "status": 200,
                        "body": {
                            "result": {
                                field: approved,
                                "sourceTable": "events",
                                "mode": "in_place",
                                "availability": {command: {"allowed": True}},
                            }
                        },
                    },
                    {
                        "status": 409,
                        "body": {
                            "error": "SQL changed",
                            "code": "FINALIZATION_SQL_CHANGED",
                        },
                    },
                ]
                read = next(
                    b
                    for b in blocks
                    if '--save "$SA_STATE_DIR/' + filename + '.json"' in b
                )
                write = next(
                    b
                    for b in blocks
                    if '{command:"' + command + '",expectedSql:.}' in b
                )
                env = {
                    **os.environ,
                    "SA": self.base,
                    "KEY_ID": "fake-id",
                    "KEY_SECRET": "fake-secret",
                    "SA_CLIENT": str(ROOT / "scripts/sa_http.py"),
                    "SA_STATE_DIR": directory,
                    "PLAN_ID": "p",
                }
                setup = 'sa_request() { python3 "$SA_CLIENT" request "$@"; };\n'
                # Separate shell calls model the user reviewing and approving the saved SQL.
                shown = subprocess.run(
                    ["bash", "-c", setup + read],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(shown.returncode, 0, shown.stderr)
                self.assertIn("approved", shown.stdout)
                applied = subprocess.run(
                    ["bash", "-c", setup + write],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(applied.returncode, 0)
                self.assertIn("FINALIZATION_SQL_CHANGED", applied.stderr)
                self.assertEqual(
                    [c["method"] for c in self.server.calls], ["GET", "PATCH"]
                )
                self.assertEqual(
                    json.loads(self.server.calls[1]["body"]),
                    {"command": command, "expectedSql": approved},
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
