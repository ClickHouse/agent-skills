#!/usr/bin/env python3
"""Small standard-library transport for Schema Advisor. Never retries writes."""

import argparse
import base64
import email.utils
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class RequestError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def retry_delay(value, now):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        try:
            return max(0, email.utils.parsedate_to_datetime(value).timestamp() - now)
        except (TypeError, ValueError, OverflowError):
            return 5


def request(
    base,
    key_id,
    key_secret,
    method,
    path,
    data=None,
    opener=None,
    clock=time.time,
    sleep=time.sleep,
    budget=120,
):
    if method not in {"GET", "POST", "PATCH"}:
        raise RequestError("Unsupported HTTP method")
    if (
        not path.startswith("/")
        or path.startswith("//")
        or "://" in path
        or "#" in path
    ):
        raise RequestError("Use a relative API path beginning with one slash")
    if not base or not key_id or not key_secret:
        raise RequestError(
            "Set SA, KEY_ID and KEY_SECRET in the environment; do not paste credentials into chat"
        )
    if data is not None:
        json.loads(data)
    open_request = opener or urllib.request.build_opener(NoRedirect()).open
    token = base64.b64encode((key_id + ":" + key_secret).encode()).decode()
    headers = {"Authorization": "Basic " + token, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    deadline = clock() + budget
    last = "No response"
    for attempt in range(3):
        remaining = deadline - clock()
        if remaining <= 0:
            break
        req = urllib.request.Request(
            base.rstrip("/") + path,
            method=method,
            headers=headers,
            data=data.encode() if data is not None else None,
        )
        transport = False
        try:
            try:
                response = open_request(req, timeout=min(30, remaining))
            except urllib.error.HTTPError as exc:
                response = exc
            with response:
                status = response.code
                response_headers = response.headers
                raw = response.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            transport = True
            status, response_headers, raw = None, {}, ""
            last = "Transport failure (" + type(exc).__name__ + ")"
        if not transport:
            try:
                body = json.loads(raw)
            except ValueError:
                body = None
            if 200 <= status < 300:
                if (
                    not isinstance(body, dict)
                    or "result" not in body
                    or body.get("error")
                ):
                    raise RequestError(
                        "HTTP success without a valid result envelope; stop and inspect the response"
                    )
                return body, status
            details = {
                k: body[k]
                for k in ["error", "code", "requestId", "issues"]
                if isinstance(body, dict) and k in body
            }
            last = (
                "HTTP "
                + str(status)
                + ": "
                + (
                    json.dumps(details)
                    if details
                    else "non-JSON or empty error response"
                )
            )
        # A timed-out write may have committed. In particular, repeating apply
        # can reverse a cutover. Leave reconciliation to the caller/agent.
        if method != "GET":
            suffix = (
                " Outcome may be unknown; read current state before retrying."
                if transport or (status is not None and status >= 500)
                else " Request rejected; fix the reported cause before continuing."
            )
            if status == 429:
                suffix += " Retry-After: " + str(
                    response_headers.get("Retry-After", "unspecified")
                )
            raise RequestError(last + suffix)
        retryable = transport or status in {429, 502, 503, 504}
        delay = (
            retry_delay(response_headers.get("Retry-After"), clock())
            if status in {429, 503}
            else 5
        )
        if not retryable or attempt == 2 or clock() + delay >= deadline:
            raise RequestError(
                last + " Read retries stopped; retain operation IDs to resume."
            )
        print(
            last + "; retrying read after " + str(delay) + " seconds", file=sys.stderr
        )
        sleep(delay)
    raise RequestError(last + " Read retry deadline reached.")


def saved_id(filename, field, base, expected_path):
    snapshot = json.loads(Path(filename).read_text())
    if (
        snapshot.get("base") != base.rstrip("/")
        or snapshot.get("path") != expected_path
    ):
        raise RequestError(
            "Saved response belongs to a different service or operation; do not reuse its ID"
        )
    if not 200 <= snapshot.get("status", 0) < 300:
        raise RequestError("Cannot extract an ID from an unsuccessful response")
    result = snapshot.get("body", {}).get("result")
    value = result.get(field) if isinstance(result, dict) else None
    if not isinstance(value, str) or not value.strip() or value == "null":
        raise RequestError(
            "Successful response has no nonempty "
            + field
            + "; stop rather than inventing an ID"
        )
    return urllib.parse.quote(value, safe="")


def save_snapshot(filename, data):
    target = Path(filename)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=".sa-response-")
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    req = sub.add_parser("request")
    req.add_argument("method", choices=["GET", "POST", "PATCH"])
    req.add_argument("path")
    req.add_argument("--data")
    req.add_argument("--save")
    ids = sub.add_parser("id")
    ids.add_argument("file")
    ids.add_argument("field", choices=["planId", "benchmarkId"])
    ids.add_argument("--from-path", required=True)
    args = parser.parse_args()
    base = os.environ.get("SA", "")
    try:
        if args.action == "id":
            print(saved_id(args.file, args.field, base, args.from_path))
        else:
            # Invalidate a prior snapshot at the explicitly chosen output path;
            # a failed new request must not leave a usable stale response there.
            if args.save:
                Path(args.save).unlink(missing_ok=True)
            body, status = request(
                base,
                os.environ.get("KEY_ID", ""),
                os.environ.get("KEY_SECRET", ""),
                args.method,
                args.path,
                args.data,
            )
            if args.save:
                save_snapshot(
                    args.save,
                    {
                        "base": base.rstrip("/"),
                        "path": args.path,
                        "status": status,
                        "body": body,
                        "receivedAt": time.time(),
                    },
                )
            print(json.dumps(body))
    except (RequestError, ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
