"""Request and response bodies (the API contract, published as OpenAPI at /docs)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .models import Order, Product

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
SKU_PATTERN = r"^[A-Z0-9][A-Z0-9-]{2,39}$"


def _cents_to_amount(cents: int) -> float:
    return round(cents / 100, 2)


def _amount_to_cents(amount: Decimal) -> int:
    return int((amount * 100).to_integral_value())


def _aware(value: datetime) -> datetime:
    """SQLite returns naive datetimes. Every timestamp this app writes is UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class ProductOut(BaseModel):
    id: int
    sku: str
    name: str
    description: str
    price: float
    stock: int
    in_stock: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, p: Product) -> ProductOut:
        return cls(
            id=p.id,
            sku=p.sku,
            name=p.name,
            description=p.description,
            price=_cents_to_amount(p.price_cents),
            stock=p.stock,
            in_stock=p.stock > 0,
            created_at=_aware(p.created_at),
            updated_at=_aware(p.updated_at),
        )


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProductCreate(_Strict):
    sku: str = Field(pattern=SKU_PATTERN, examples=["KB-1001"])
    name: str = Field(min_length=1, max_length=120)
    description: str = Field("", max_length=1000)
    price: Decimal = Field(ge=0, le=100_000, decimal_places=2)
    stock: int = Field(0, ge=0, le=1_000_000)

    def price_cents(self) -> int:
        return _amount_to_cents(self.price)


class ProductUpdate(_Strict):
    name: str | None = Field(None, min_length=1, max_length=120)
    description: str | None = Field(None, max_length=1000)
    price: Decimal | None = Field(None, ge=0, le=100_000, decimal_places=2)
    stock: int | None = Field(None, ge=0, le=1_000_000)

    def changes(self) -> dict:
        data = self.model_dump(exclude_unset=True, exclude_none=True)
        if "price" in data:
            data["price_cents"] = _amount_to_cents(data.pop("price"))
        return data


class OrderItemIn(_Strict):
    product_id: int = Field(gt=0)
    quantity: int = Field(ge=1, le=10)


class OrderCreate(_Strict):
    customer_email: str = Field(max_length=254, pattern=EMAIL_PATTERN, examples=["pat@example.com"])
    items: list[OrderItemIn] = Field(min_length=1, max_length=20)

    @field_validator("customer_email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value


class OrderItemOut(BaseModel):
    product_id: int
    product_name: str
    quantity: int
    unit_price: float
    line_total: float


class OrderOut(BaseModel):
    id: int
    customer_email: str
    status: str
    total: float
    created_at: datetime
    items: list[OrderItemOut]

    @classmethod
    def from_model(cls, o: Order) -> OrderOut:
        return cls(
            id=o.id,
            customer_email=o.customer_email,
            status=o.status,
            total=_cents_to_amount(o.total_cents),
            created_at=_aware(o.created_at),
            items=[
                OrderItemOut(
                    product_id=i.product_id,
                    product_name=i.product_name,
                    quantity=i.quantity,
                    unit_price=_cents_to_amount(i.unit_price_cents),
                    line_total=_cents_to_amount(i.unit_price_cents * i.quantity),
                )
                for i in o.items
            ],
        )


class ErrorOut(BaseModel):
    """Every error response has this shape. Clients branch on `error`, never on `message`."""

    error: str
    message: str


class ValidationErrorOut(ErrorOut):
    """422: the request body or query parameters are invalid."""

    details: list[str]


class InsufficientStockOut(ErrorOut):
    """409 from POST /orders: not enough stock. Nothing was reserved."""

    product_id: int
    available: int
