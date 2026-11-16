"""Business logic. Works on a SQLAlchemy session and knows nothing about HTTP."""

from __future__ import annotations

import json
from collections.abc import Iterable

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import Order, OrderItem, OutboxEvent, Product, utcnow
from .schemas import OrderItemIn


class NotFoundError(Exception):
    def __init__(self, kind: str, ident: int):
        super().__init__(f"{kind} {ident} not found")
        self.kind = kind
        self.ident = ident


class ConflictError(Exception):
    pass


class InsufficientStockError(Exception):
    def __init__(self, product_id: int, requested: int, available: int):
        super().__init__(f"Only {available} left in stock for product {product_id} (requested {requested})")
        self.product_id = product_id
        self.requested = requested
        self.available = available


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_products(session: Session, query: str | None = None, limit: int = 100) -> list[Product]:
    stmt = select(Product).order_by(Product.id).limit(limit)
    if query:
        pattern = f"%{_escape_like(query.lower())}%"
        stmt = stmt.where(
            or_(func.lower(Product.name).like(pattern, escape="\\"), func.lower(Product.sku).like(pattern, escape="\\"))
        )
    return list(session.scalars(stmt))


def get_product(session: Session, product_id: int) -> Product:
    product = session.get(Product, product_id)
    if product is None:
        raise NotFoundError("product", product_id)
    return product


def create_product(session: Session, *, sku: str, name: str, description: str, price_cents: int, stock: int) -> Product:
    product = Product(sku=sku, name=name, description=description, price_cents=price_cents, stock=stock)
    session.add(product)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError(f"A product with SKU {sku} already exists") from exc
    return product


def update_product(session: Session, product_id: int, changes: dict) -> Product:
    product = get_product(session, product_id)
    for field, value in changes.items():
        setattr(product, field, value)
    session.commit()
    return product


def place_order(session: Session, customer_email: str, items: Iterable[OrderItemIn]) -> Order:
    """Reserve stock, write the order and its outbox event in ONE transaction.

    Stock is decremented with a conditional UPDATE (`... WHERE stock >= qty`), which
    is atomic on SQLite and PostgreSQL: two customers can't buy the last unit.
    """
    quantities: dict[int, int] = {}
    for item in items:  # the same product twice in one order becomes one line
        quantities[item.product_id] = quantities.get(item.product_id, 0) + item.quantity

    products = {p.id: p for p in session.scalars(select(Product).where(Product.id.in_(quantities)))}
    missing = sorted(set(quantities) - set(products))
    if missing:
        raise NotFoundError("product", missing[0])

    now = utcnow()
    order = Order(customer_email=customer_email, status="PLACED", total_cents=0, created_at=now)
    total = 0
    # Always lock rows in the same order (by id) so concurrent orders can't deadlock.
    for product_id in sorted(quantities):
        qty = quantities[product_id]
        result = session.execute(
            update(Product)
            .where(Product.id == product_id, Product.stock >= qty)
            .values(stock=Product.stock - qty, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            session.rollback()  # undo stock already reserved for earlier lines
            available = session.scalar(select(Product.stock).where(Product.id == product_id)) or 0
            raise InsufficientStockError(product_id, qty, available)
        product = products[product_id]
        order.items.append(
            OrderItem(
                product_id=product_id, product_name=product.name, unit_price_cents=product.price_cents, quantity=qty
            )
        )
        total += product.price_cents * qty

    order.total_cents = total
    session.add(order)
    session.flush()  # assigns order.id
    session.add(
        OutboxEvent(
            event_type="order.placed",
            aggregate_type="order",
            aggregate_id=str(order.id),
            payload=json.dumps(
                {
                    "order_id": order.id,
                    "customer_email": customer_email,
                    "total_cents": total,
                    "items": [{"product_id": i.product_id, "quantity": i.quantity} for i in order.items],
                    "placed_at": now.isoformat(),
                }
            ),
            created_at=now,
        )
    )
    session.commit()
    session.expire_all()  # stock values changed in the database, not in loaded objects
    return order


def get_order(session: Session, order_id: int) -> Order:
    order = session.get(Order, order_id)
    if order is None:
        raise NotFoundError("order", order_id)
    return order


def list_orders(session: Session, customer_email: str, limit: int = 50) -> list[Order]:
    stmt = (
        select(Order)
        .where(Order.customer_email == customer_email.strip().lower())
        .order_by(Order.id.desc())
        .limit(limit)
    )
    return list(session.scalars(stmt))
