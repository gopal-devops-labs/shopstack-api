"""Operational endpoints and cross-cutting behavior: probes, version, metrics,
request IDs, security headers, docs toggle, fault injection, tracing."""

import json
import time

from shopstack_api.migrate import head_revision


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_reports_schema_revision(client):
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["schema_revision"] == head_revision()


def test_readyz_not_ready_before_migration(database_url, make_client):
    client = make_client()  # database exists but migrations never ran
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["reason"] == "schema_not_migrated"
    assert client.get("/healthz").status_code == 200  # liveness is unaffected


def test_readyz_not_ready_when_database_unreachable(make_client):
    client = make_client(database_url="postgresql://user:pw@127.0.0.1:1/nothing")
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["reason"] == "database_unreachable"
    assert "pw" not in response.text  # never leak the connection string


def test_readyz_does_not_hang_when_database_hangs(make_client, seeded, monkeypatch):
    import threading

    import shopstack_api.main

    release = threading.Event()
    monkeypatch.setattr(shopstack_api.main, "ping", lambda _engine: release.wait(10))  # a frozen database
    client = make_client(readiness_timeout_seconds=0.2)
    start = time.perf_counter()
    first = client.get("/readyz")
    assert first.status_code == 503
    assert first.json()["reason"] == "database_timeout"
    assert time.perf_counter() - start < 2
    # The stuck check still holds its slot: later probes answer at once, no new threads.
    assert client.get("/readyz").json()["reason"] == "previous_check_still_running"
    release.set()


def test_readyz_stays_ready_when_the_schema_table_is_locked(make_client, seeded, monkeypatch):
    """A migration holding a lock on alembic_version must not take every pod out of the
    Service: the database answered, so a process that has seen the schema stays ready."""
    import shopstack_api.main
    from shopstack_api.db import SchemaLockedError

    client = make_client()
    assert client.get("/readyz").status_code == 200  # sees the migrated schema first

    def locked(_engine):
        raise SchemaLockedError

    monkeypatch.setattr(shopstack_api.main, "ping", locked)
    body = client.get("/readyz").json()
    assert body["status"] == "ready"
    assert body["schema_locked"] is True
    assert body["schema_revision"] == head_revision()


def test_readyz_not_ready_when_schema_table_locked_before_first_check(make_client, seeded, monkeypatch):
    """A new process that has never read the schema can't vouch for it: not ready."""
    import shopstack_api.main
    from shopstack_api.db import SchemaLockedError

    def locked(_engine):
        raise SchemaLockedError

    monkeypatch.setattr(shopstack_api.main, "ping", locked)
    response = make_client().get("/readyz")
    assert response.status_code == 503
    assert response.json()["reason"] == "schema_locked"


def test_readyz_answers_quickly_under_a_real_schema_lock(database_url, make_client, seeded):
    """PostgreSQL: with an ACCESS EXCLUSIVE lock on alembic_version (as a migration can
    take), the check gives up on the lock after READINESS_LOCK_TIMEOUT_MS and stays ready."""
    import pytest
    from sqlalchemy import text

    from shopstack_api.db import backend_name, create_db_engine

    if backend_name(database_url) != "postgresql":
        pytest.skip("lock_timeout is a PostgreSQL setting; run `make test-postgres`")
    client = make_client()
    assert client.get("/readyz").status_code == 200
    engine = create_db_engine(database_url)
    try:
        with engine.connect() as conn:
            conn.execute(text("LOCK TABLE alembic_version IN ACCESS EXCLUSIVE MODE"))
            start = time.perf_counter()
            response = client.get("/readyz")
            elapsed = time.perf_counter() - start
            conn.rollback()
    finally:
        engine.dispose()
    assert response.status_code == 200
    assert response.json()["schema_locked"] is True
    assert elapsed < 1.5


def test_version(make_client, seeded):
    client = make_client(app_version="1.2.3", git_sha="abc1234def", build_time="2026-11-16T10:00:00Z")
    body = client.get("/version").json()
    assert body["service"] == "shopstack-api"
    assert body["version"] == "1.2.3"
    assert body["git_sha"] == "abc1234def"
    assert body["environment"] == "test"
    assert body["host"]


def test_response_headers(client):
    response = client.get("/api/v1/products")
    assert response.headers["X-Request-ID"]
    assert response.headers["X-Served-By"]
    assert response.headers["X-App-Version"]
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"


def test_request_id_is_propagated_or_replaced(client):
    assert client.get("/healthz", headers={"X-Request-ID": "abc-123"}).headers["X-Request-ID"] == "abc-123"
    unsafe = client.get("/healthz", headers={"X-Request-ID": "bad id\nwith newline"}).headers["X-Request-ID"]
    assert unsafe != "bad id\nwith newline" and len(unsafe) == 32


def test_metrics_use_route_templates(client):
    client.get("/api/v1/products/1")
    client.get("/api/v1/products/2")
    body = client.get("/metrics").text
    assert 'route="/api/v1/products/{product_id}"' in body
    assert 'route="/api/v1/products/1"' not in body  # raw IDs would explode cardinality
    assert "shopstack_build_info" in body
    assert "process_resident_memory_bytes" in body or "process_cpu_seconds_total" in body or "python_info" in body


def test_docs_can_be_disabled(make_client, seeded):
    assert make_client().get("/docs").status_code == 200
    client = make_client(docs_enabled=False)
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_chaos_error_rate_affects_business_endpoints_only(make_client, seeded):
    client = make_client(chaos_error_rate=1.0)
    response = client.get("/api/v1/products")
    assert response.status_code == 503
    assert response.json()["error"] == "chaos_injected"
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 200
    assert 'route="/api/v1/products",status="503"' in client.get("/metrics").text


def test_chaos_latency(make_client, seeded):
    client = make_client(chaos_latency_ms=200)
    start = time.perf_counter()
    assert client.get("/api/v1/products").status_code == 200
    assert time.perf_counter() - start >= 0.2


def test_unknown_route_returns_json_404(client):
    response = client.get("/nope")
    assert response.status_code == 404
    assert response.json()["error"] == "not_found"


def test_tracing_creates_http_and_sql_spans(make_client, seeded, settings):
    from dataclasses import replace

    from fastapi.testclient import TestClient
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from shopstack_api.main import create_app

    exporter = InMemorySpanExporter()
    app = create_app(replace(settings, otel_enabled=True), span_exporter=exporter)
    with TestClient(app) as client:
        assert client.get("/api/v1/products").status_code == 200
        client.get("/healthz")  # excluded from tracing
    names = [span.name for span in exporter.get_finished_spans()]
    assert any("GET /api/v1/products" in name for name in names)
    assert any(span.attributes.get("db.system") or span.attributes.get("db.system.name")
               for span in exporter.get_finished_spans())  # fmt: skip
    assert not any("/healthz" in name for name in names)


def log_lines(capsys) -> list[dict]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]


def test_unexpected_error_returns_generic_500(make_client, seeded, capsys, monkeypatch):
    """A generic 500 for the client; the details go to the log only."""
    import shopstack_api.services

    def broken(*_args, **_kwargs):
        raise RuntimeError("cannot reach db-secret-host:5432")

    monkeypatch.setattr(shopstack_api.services, "list_products", broken)
    client = make_client(log_format="json")  # created here so its log handler writes to capsys
    response = client.get("/api/v1/products")
    assert response.status_code == 500
    assert response.json() == {"error": "internal_error", "message": "Unexpected error"}
    assert "db-secret-host" not in response.text
    errors = [line for line in log_lines(capsys) if line["msg"] == "unhandled error"]
    assert len(errors) == 1
    assert "db-secret-host" in errors[0]["exception"]


def test_request_log_line(make_client, seeded, capsys):
    """One JSON line per request with the request ID; no query string; probes and scrapes not logged."""
    client = make_client(log_format="json")
    capsys.readouterr()  # drop the startup lines
    client.get("/api/v1/products", params={"q": "private-search"}, headers={"X-Request-ID": "log-line-check"})
    for path in ("/healthz", "/readyz", "/metrics"):
        assert client.get(path).status_code == 200
    requests = [line for line in log_lines(capsys) if line["msg"] == "request"]
    assert len(requests) == 1
    line = requests[0]
    assert line["request_id"] == "log-line-check"
    assert line["path"] == "/api/v1/products"
    assert "private-search" not in json.dumps(line)  # query strings can hold personal data
    assert (line["method"], line["route"], line["status"]) == ("GET", "/api/v1/products", 200)
    assert (line["service"], line["level"]) == ("shopstack-api", "info")
    assert isinstance(line["duration_ms"], float)
