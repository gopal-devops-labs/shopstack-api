"""Orders: stock reservation, totals, the transactional outbox, concurrency."""

import json
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session

from shopstack_api import services as svc
from shopstack_api.models import OutboxEvent, Product
from shopstack_api.schemas import OrderItemIn

ADMIN = {"X-API-Key": "test-admin-key"}  # matches ADMIN_KEY in conftest.py


def order(product_id: int, quantity: int, email: str = "Pat@Example.com") -> dict:
    return {"customer_email": email, "items": [{"product_id": product_id, "quantity": quantity}]}


def stock_of(client, product_id: int) -> int:
    return client.get(f"/api/v1/products/{product_id}").json()["stock"]


def test_place_order(client, seeded):
    response = client.post("/api/v1/orders", json=order(1, 2))
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "PLACED"
    assert body["customer_email"] == "pat@example.com"  # normalized
    assert body["total"] == 179.98
    assert body["items"] == [
        {
            "product_id": 1,
            "product_name": "Mechanical Keyboard",
            "quantity": 2,
            "unit_price": 89.99,
            "line_total": 179.98,
        }
    ]
    assert stock_of(client, 1) == 23

    with Session(seeded) as session:
        event = session.scalars(select(OutboxEvent)).one()
    assert event.event_type == "order.placed"
    assert event.aggregate_id == str(body["id"])
    assert event.published_at is None  # waiting for the relay to publish it to Kafka
    assert json.loads(event.payload)["total_cents"] == 17998


def test_same_product_twice_becomes_one_line(client):
    body = {"customer_email": "a@b.co", "items": [{"product_id": 5, "quantity": 1}, {"product_id": 5, "quantity": 2}]}
    response = client.post("/api/v1/orders", json=body)
    assert response.status_code == 201
    assert [(i["product_id"], i["quantity"]) for i in response.json()["items"]] == [(5, 3)]


def test_insufficient_stock_rejects_whole_order(client):
    # product 1 has plenty, product 6 has only 3: nothing may be reserved
    body = {"customer_email": "a@b.co", "items": [{"product_id": 1, "quantity": 1}, {"product_id": 6, "quantity": 4}]}
    response = client.post("/api/v1/orders", json=body)
    assert response.status_code == 409
    assert response.json()["error"] == "insufficient_stock"
    assert response.json()["available"] == 3
    assert stock_of(client, 1) == 25
    assert stock_of(client, 6) == 3


def test_out_of_stock_product(client):
    response = client.post("/api/v1/orders", json=order(7, 1))
    assert response.status_code == 409


def test_unknown_product(client):
    response = client.post("/api/v1/orders", json=order(999, 1))
    assert response.status_code == 404


def test_order_validation(client):
    for bad in (
        order(1, 0),
        order(1, 11),
        order(1, 1, email="not-an-email"),
        {"customer_email": "a@b.co", "items": []},
    ):
        response = client.post("/api/v1/orders", json=bad)
        assert response.status_code == 422, bad


def test_get_and_list_orders(client):
    first = client.post("/api/v1/orders", json=order(1, 1)).json()
    second = client.post("/api/v1/orders", json=order(2, 1)).json()
    client.post("/api/v1/orders", json=order(3, 1, email="someone-else@example.com"))

    assert client.get(f"/api/v1/orders/{first['id']}").json()["total"] == 89.99
    assert client.get("/api/v1/orders/999").status_code == 404
    listed = client.get("/api/v1/orders", params={"email": "PAT@example.com "}).json()
    assert [o["id"] for o in listed] == [second["id"], first["id"]]  # newest first


def test_order_keeps_name_and_price_snapshot(client):
    """ORD-06: an order shows the name and price at the time it was placed."""
    placed = client.post("/api/v1/orders", json=order(1, 1)).json()
    renamed = client.patch("/api/v1/products/1", json={"name": "Keyboard v2", "price": 99.99}, headers=ADMIN)
    assert renamed.status_code == 200
    item = client.get(f"/api/v1/orders/{placed['id']}").json()["items"][0]
    assert (item["product_name"], item["unit_price"]) == ("Mechanical Keyboard", 89.99)


def test_order_list_stops_at_50_newest_first(client, seeded):
    """ORD-08: at most 50 orders per customer, newest first; older ones are left out."""
    assert client.patch("/api/v1/products/1", json={"stock": 100}, headers=ADMIN).status_code == 200
    with Session(seeded) as session:
        ids = [svc.place_order(session, "pat@example.com", [OrderItemIn(product_id=1, quantity=1)]).id
               for _ in range(51)]  # fmt: skip
    listed = [o["id"] for o in client.get("/api/v1/orders", params={"email": "pat@example.com"}).json()]
    assert listed == sorted(ids, reverse=True)[:50]
    assert ids[0] not in listed  # the oldest order is the one left out


def test_order_metrics(client):
    client.post("/api/v1/orders", json=order(1, 1))
    client.post("/api/v1/orders", json=order(7, 1))  # out of stock
    metrics = client.get("/metrics").text
    assert "shopstack_orders_placed_total 1.0" in metrics
    assert 'shopstack_order_failures_total{reason="insufficient_stock"} 1.0' in metrics
    assert "shopstack_order_value_cents_total 8999.0" in metrics


def test_concurrent_orders_never_oversell(seeded):
    """Ten buyers race for the last 3 laptop stands: exactly 3 win."""
    results: list[str] = []
    lock = threading.Lock()

    def buy():
        with Session(seeded) as session:
            try:
                svc.place_order(session, "race@example.com", [OrderItemIn(product_id=6, quantity=1)])
                outcome = "ok"
            except svc.InsufficientStockError:
                outcome = "sold_out"
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=buy) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count("ok") == 3
    assert results.count("sold_out") == 7
    with Session(seeded) as session:
        assert session.get(Product, 6).stock == 0
