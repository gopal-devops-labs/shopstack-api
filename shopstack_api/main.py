"""ShopStack API (middleware tier).

Run locally:  uvicorn --factory shopstack_api.main:create_app --port 8000
"""

import asyncio
import hmac
import logging
import random
import re
import socket
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import SERVICE_NAME
from . import services as svc
from .config import Settings, load_settings
from .db import SchemaLockedError, backend_name, create_db_engine, describe_database, ping
from .observability import Metrics, configure_logging, request_id_var, setup_tracing
from .schemas import (
    ErrorOut,
    InsufficientStockOut,
    OrderCreate,
    OrderOut,
    ProductCreate,
    ProductOut,
    ProductUpdate,
    ValidationErrorOut,
)

log = logging.getLogger("shopstack.api")
HOST = socket.gethostname()
REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
OPS_PATHS = ("/healthz", "/readyz", "/metrics")
NOTHING_TO_UPDATE = "Nothing to update: send at least one of name, description, price, stock"


class ApiError(Exception):
    def __init__(self, status: int, error: str, message: str, details: list[str] | None = None):
        super().__init__(message)
        self.status = status
        self.error = error
        self.message = message
        self.details = details


ERROR_RESPONSES = {
    401: {"model": ErrorOut, "description": "Missing or invalid X-API-Key"},
    404: {"model": ErrorOut, "description": "Not found"},
    409: {"model": ErrorOut, "description": "Conflict"},
    422: {"model": ValidationErrorOut, "description": "Invalid request (body or query parameters)"},
    503: {"model": ErrorOut, "description": "Temporarily unavailable (fault injection, or admin endpoints disabled)"},
}


def create_app(settings: Settings | None = None, engine: Engine | None = None, span_exporter=None) -> FastAPI:
    settings = settings or load_settings()
    configure_logging(SERVICE_NAME, settings.log_level, settings.log_format)
    engine = engine or create_db_engine(settings.database_url, settings.db_pool_size, settings.db_statement_timeout_ms)
    session_factory = sessionmaker(engine, expire_on_commit=False)
    metrics = Metrics(SERVICE_NAME, settings.app_version, settings.git_sha)
    database = backend_name(settings.database_url)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        log.info(
            "starting",
            extra={
                "fields": {
                    "version": settings.app_version,
                    "git_sha": settings.git_sha,
                    "environment": settings.environment,
                    "database": describe_database(settings.database_url),
                    "admin_enabled": bool(settings.admin_api_key),
                    "tracing": settings.otel_enabled,
                }
            },
        )
        if settings.chaos_latency_ms or settings.chaos_error_rate:
            log.warning(
                "chaos settings are ON",
                extra={"fields": {"latency_ms": settings.chaos_latency_ms, "error_rate": settings.chaos_error_rate}},
            )
        yield
        log.info("stopping")
        engine.dispose()

    app = FastAPI(
        title="ShopStack API",
        version=settings.app_version,
        description="Products and orders for the ShopStack sample store (the middleware tier).",
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
        lifespan=lifespan,
    )

    # ---------------------------------------------------------------- middleware
    @app.middleware("http")
    async def request_context(request: Request, call_next):
        incoming = request.headers.get("x-request-id", "")
        request_id = incoming if REQUEST_ID_PATTERN.match(incoming) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        path = request.url.path
        start = time.perf_counter()
        metrics.in_flight.inc()
        try:
            response = await call_next(request)
        except Exception:  # last resort: log the details, return a generic 500
            log.exception("unhandled error", extra={"fields": {"path": path}})
            response = JSONResponse({"error": "internal_error", "message": "Unexpected error"}, status_code=500)
        finally:
            metrics.in_flight.dec()
        elapsed = time.perf_counter() - start
        route = getattr(request.scope.get("route"), "path", "unmatched")
        metrics.observe(request.method, route, response.status_code, elapsed)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Served-By"] = HOST
        response.headers["X-App-Version"] = settings.app_version
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        if path not in OPS_PATHS:  # keep probe and scrape noise out of the logs
            log.info(
                "request",
                extra={
                    "fields": {
                        "method": request.method,
                        "path": path,
                        "route": route,
                        "status": response.status_code,
                        "duration_ms": round(elapsed * 1000, 1),
                    }
                },
            )
        request_id_var.reset(token)
        return response

    # ------------------------------------------------------------ error handlers
    @app.exception_handler(ApiError)
    async def api_error(_request: Request, exc: ApiError):
        body = {"error": exc.error, "message": exc.message}
        if exc.details is not None:  # 422 bodies always carry a details list (ValidationErrorOut)
            body["details"] = exc.details
        return JSONResponse(body, status_code=exc.status)

    @app.exception_handler(svc.NotFoundError)
    async def not_found(_request: Request, exc: svc.NotFoundError):
        return JSONResponse({"error": "not_found", "message": str(exc)}, status_code=404)

    @app.exception_handler(svc.ConflictError)
    async def conflict(_request: Request, exc: svc.ConflictError):
        return JSONResponse({"error": "conflict", "message": str(exc)}, status_code=409)

    @app.exception_handler(svc.InsufficientStockError)
    async def insufficient_stock(_request: Request, exc: svc.InsufficientStockError):
        return JSONResponse(
            {
                "error": "insufficient_stock",
                "message": str(exc),
                "product_id": exc.product_id,
                "available": exc.available,
            },
            status_code=409,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_failed(_request: Request, exc: RequestValidationError):
        details = [f"{'.'.join(str(p) for p in e['loc'][1:]) or 'body'}: {e['msg']}" for e in exc.errors()]
        return JSONResponse(
            {"error": "validation_failed", "message": "; ".join(details), "details": details}, status_code=422
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request: Request, exc: StarletteHTTPException):
        error = "not_found" if exc.status_code == 404 else "http_error"
        return JSONResponse({"error": error, "message": str(exc.detail)}, status_code=exc.status_code)

    # -------------------------------------------------------------- dependencies
    def get_session() -> Iterator[Session]:
        with session_factory() as session:
            yield session

    api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False, description="Admin key (ADMIN_API_KEY)")

    def require_admin(api_key: Annotated[str | None, Security(api_key_header)]) -> None:
        if not settings.admin_api_key:
            raise ApiError(503, "admin_disabled", "Admin endpoints are disabled: ADMIN_API_KEY is not set")
        if not api_key or not hmac.compare_digest(api_key.encode(), settings.admin_api_key.encode()):
            raise ApiError(401, "unauthorized", "Missing or invalid X-API-Key header")

    SessionDep = Annotated[Session, Depends(get_session)]  # noqa: N806 - type alias, FastAPI style

    async def chaos() -> None:
        """Fault injection for SRE drills (alerts, retries, rollbacks). Off by default.
        Applies to business endpoints only; probes and metrics are never affected."""
        if settings.chaos_latency_ms:
            await asyncio.sleep(settings.chaos_latency_ms / 1000)
        if settings.chaos_error_rate and random.random() < settings.chaos_error_rate:  # noqa: S311 - not crypto
            raise ApiError(503, "chaos_injected", "Failure injected by CHAOS_ERROR_RATE")

    # ---------------------------------------------------------- ops endpoints
    @app.get("/healthz", tags=["ops"])
    def healthz():
        """Liveness: the process is up. Never touches the database, so a database
        outage doesn't make the platform restart healthy processes."""
        return {"status": "ok"}

    check_lock = threading.Lock()
    # The last schema revision this process read, for checks that hit a locked schema table.
    last_seen = {"revision": None}

    def ping_once() -> str | None:
        try:
            revision = ping(engine)
            if revision is not None:
                last_seen["revision"] = revision
            return revision
        finally:
            check_lock.release()

    def not_ready(reason: str) -> JSONResponse:
        return JSONResponse({"status": "not_ready", "reason": reason, "database": database}, status_code=503)

    @app.get("/readyz", tags=["ops"])
    async def readyz():
        """Readiness: the database answers and the schema has been migrated.
        Any migrated revision counts, so old and new versions both stay ready
        during a rolling update (migrations must be backward compatible).

        The check has its own time limit, and only one runs at a time: if the
        database hangs, probes get a quick 503 instead of piling up stuck threads.

        If a migration holds a lock on the schema table, the database still
        answered: a process that has already seen a migrated schema stays ready
        (`schema_locked: true`) instead of every pod leaving the Service at once."""
        if not check_lock.acquire(blocking=False):
            return not_ready("previous_check_still_running")
        try:
            revision = await asyncio.wait_for(asyncio.to_thread(ping_once), settings.readiness_timeout_seconds)
        except SchemaLockedError:
            if last_seen["revision"] is None:
                return not_ready("schema_locked")
            log.info("readiness: schema table locked, using the last revision seen")
            return {
                "status": "ready",
                "database": database,
                "schema_revision": last_seen["revision"],
                "schema_locked": True,
            }
        except TimeoutError:
            log.warning(
                "readiness check timed out", extra={"fields": {"timeout_s": settings.readiness_timeout_seconds}}
            )
            return not_ready("database_timeout")
        except Exception as exc:  # noqa: BLE001 - any failure means "not ready"
            log.warning("readiness check failed", extra={"fields": {"error": type(exc).__name__}})
            return not_ready("database_unreachable")
        if revision is None:
            return not_ready("schema_not_migrated")
        return {"status": "ready", "database": database, "schema_revision": revision}

    @app.get("/version", tags=["ops"])
    def version():
        return {
            "service": SERVICE_NAME,
            "version": settings.app_version,
            "git_sha": settings.git_sha,
            "build_time": settings.build_time,
            "environment": settings.environment,
            "host": HOST,
        }

    @app.get("/metrics", tags=["ops"], include_in_schema=False)
    def prometheus_metrics():
        body, content_type = metrics.render()
        return Response(body, media_type=content_type)

    # ------------------------------------------------------------ business API
    # Every /api/v1 route can answer 404, 422 and 503, so they are declared once here. Declaring 422
    # replaces FastAPI's default {"detail": [...]} schema with the body this API really sends.
    api = APIRouter(
        prefix="/api/v1",
        dependencies=[Depends(chaos)],
        responses={k: ERROR_RESPONSES[k] for k in (404, 422, 503)},
    )

    @api.get("/products", response_model=list[ProductOut], tags=["products"])
    def list_products(session: SessionDep, q: Annotated[str | None, Query(max_length=100)] = None):
        return [ProductOut.from_model(p) for p in svc.list_products(session, q)]

    @api.get("/products/{product_id}", response_model=ProductOut, tags=["products"])
    def get_product(product_id: int, session: SessionDep):
        return ProductOut.from_model(svc.get_product(session, product_id))

    @api.post(
        "/products",
        response_model=ProductOut,
        status_code=201,
        tags=["admin"],
        dependencies=[Depends(require_admin)],
        responses={k: ERROR_RESPONSES[k] for k in (401, 409)},
    )
    def create_product(body: ProductCreate, session: SessionDep):
        product = svc.create_product(
            session,
            sku=body.sku,
            name=body.name,
            description=body.description,
            price_cents=body.price_cents(),
            stock=body.stock,
        )
        log.info("product created", extra={"fields": {"product_id": product.id, "sku": product.sku}})
        return ProductOut.from_model(product)

    @api.patch(
        "/products/{product_id}",
        response_model=ProductOut,
        tags=["admin"],
        dependencies=[Depends(require_admin)],
        responses={401: ERROR_RESPONSES[401]},
    )
    def update_product(product_id: int, body: ProductUpdate, session: SessionDep):
        changes = body.changes()
        if not changes:  # an empty body, or only nulls, would silently change nothing
            raise ApiError(422, "validation_failed", NOTHING_TO_UPDATE, details=[NOTHING_TO_UPDATE])
        product = svc.update_product(session, product_id, changes)
        log.info("product updated", extra={"fields": {"product_id": product_id, "fields_changed": sorted(changes)}})
        return ProductOut.from_model(product)

    @api.post(
        "/orders",
        response_model=OrderOut,
        status_code=201,
        tags=["orders"],
        responses={409: {"model": InsufficientStockOut, "description": "Not enough stock; nothing was reserved"}},
    )
    def place_order(body: OrderCreate, session: SessionDep):
        try:
            order = svc.place_order(session, body.customer_email, body.items)
        except svc.InsufficientStockError:
            metrics.order_failures.labels("insufficient_stock").inc()
            raise
        except svc.NotFoundError:
            metrics.order_failures.labels("unknown_product").inc()
            raise
        metrics.orders_placed.inc()
        metrics.order_value.inc(order.total_cents)
        log.info(
            "order placed",
            extra={"fields": {"order_id": order.id, "total_cents": order.total_cents, "lines": len(order.items)}},
        )
        return OrderOut.from_model(order)

    @api.get("/orders", response_model=list[OrderOut], tags=["orders"])
    def list_orders(session: SessionDep, email: Annotated[str, Query(min_length=3, max_length=254)]):
        return [OrderOut.from_model(o) for o in svc.list_orders(session, email)]

    @api.get("/orders/{order_id}", response_model=OrderOut, tags=["orders"])
    def get_order(order_id: int, session: SessionDep):
        return OrderOut.from_model(svc.get_order(session, order_id))

    app.include_router(api)
    setup_tracing(app, settings, engine, exporter=span_exporter)
    return app
