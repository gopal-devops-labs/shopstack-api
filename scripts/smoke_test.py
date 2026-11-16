#!/usr/bin/env python3
"""Smoke test for a running ShopStack API (any platform).

Uses only the Python standard library, so it runs anywhere Python 3 does: a
laptop, a CI runner, a Kubernetes Job, an Ansible control node.

    python scripts/smoke_test.py --url http://localhost:8000
    python scripts/smoke_test.py --url ... --write      # also places a real test order

Read-only by default, so it is safe to run against production after a deploy.
Checks this service only; the end-to-end check of the whole store (web + API)
lives in the shopstack system repo. Exit code 0 = all checks passed, 1 = a check failed.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

RESULTS: list[tuple[bool, str]] = []


def request(method: str, url: str, body: dict | None = None, timeout: float = 5.0) -> tuple[int, str]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("X-Request-ID", f"smoke-api-{int(time.time())}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - URL comes from the operator
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((ok, name))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{f'  ({detail})' if detail else ''}")
    return ok


def wait_until_ready(url: str, retries: int) -> None:
    """Retry readiness first, so the script can run right after a deploy starts."""
    for attempt in range(1, retries + 1):
        try:
            if request("GET", f"{url}/readyz")[0] == 200:
                return
        except OSError:
            pass
        if attempt < retries:
            time.sleep(3)


def run(url: str, write: bool, retries: int) -> None:
    wait_until_ready(url, retries)
    try:
        status, _ = request("GET", f"{url}/healthz")
        check("/healthz is 200", status == 200, f"got {status}")
        status, body = request("GET", f"{url}/readyz")
        check("/readyz is 200", status == 200, body.strip()[:120])
        status, body = request("GET", f"{url}/version")
        version = json.loads(body) if status == 200 else {}
        check("/version", status == 200, f"{version.get('version')} {version.get('git_sha')}")
        status, body = request("GET", f"{url}/metrics")
        check("/metrics exposes http_requests_total", status == 200 and "http_requests_total" in body)

        status, body = request("GET", f"{url}/api/v1/products")
        products = json.loads(body) if status == 200 else []
        check("lists products", status == 200 and len(products) > 0, f"{len(products)} products")
        if products:
            status, _ = request("GET", f"{url}/api/v1/products/{products[0]['id']}")
            check("gets one product", status == 200, f"got {status}")

        if write:
            in_stock = [p for p in products if p.get("stock", 0) > 0]
            if not check("an in-stock product exists for the test order", bool(in_stock)):
                return
            order = {
                "customer_email": "smoke-test@example.com",
                "items": [{"product_id": in_stock[0]["id"], "quantity": 1}],
            }
            status, body = request("POST", f"{url}/api/v1/orders", order)
            created = json.loads(body) if status == 201 else {}
            check("places an order", status == 201, f"order {created.get('id')}" if created else body[:120])
            if created:
                status, _ = request("GET", f"{url}/api/v1/orders/{created['id']}")
                check("reads the order back", status == 200, f"got {status}")
    except OSError as exc:
        check(f"API reachable at {url}", False, str(exc))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://localhost:8000", help="API base URL")
    parser.add_argument("--write", action="store_true", help="also place a test order (changes data)")
    parser.add_argument("--retries", type=int, default=10, help="wait for readiness up to N x 3 seconds")
    args = parser.parse_args()

    run(args.url.rstrip("/"), args.write, args.retries)
    failed = [name for ok, name in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
