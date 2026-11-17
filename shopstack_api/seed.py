"""Sample catalog. Safe to run repeatedly: products that already exist are skipped."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Product

SAMPLE_PRODUCTS = [
    ("KB-1001", "Mechanical Keyboard", "Tenkeyless keyboard with hot-swappable switches.", 8999, 25),
    ("MN-2001", "27-inch Monitor", "QHD IPS monitor with a height-adjustable stand.", 27900, 10),
    ("HS-3001", "Noise-cancelling Headset", "Wireless headset with a boom microphone.", 12950, 15),
    ("DK-4001", "USB-C Dock", "Dual-display dock with 100 W pass-through charging.", 15900, 8),
    ("MS-5001", "Ergonomic Mouse", "Vertical mouse that reduces wrist strain.", 4999, 40),
    ("LS-6001", "Laptop Stand", "Aluminium stand with six height settings.", 3950, 3),
    ("WC-7001", "1080p Webcam", "Webcam with a privacy shutter and dual microphones.", 6900, 0),
    ("DL-8001", "LED Desk Lamp", "Dimmable lamp with a USB charging port (model DL-8001-GS26).", 3499, 12),
]


def seed(session: Session) -> int:
    """Insert missing sample products. Returns how many were added."""
    existing = set(session.scalars(select(Product.sku)))
    added = 0
    for sku, name, description, price_cents, stock in SAMPLE_PRODUCTS:
        if sku in existing:
            continue
        session.add(Product(sku=sku, name=name, description=description, price_cents=price_cents, stock=stock))
        added += 1
    session.commit()
    return added
