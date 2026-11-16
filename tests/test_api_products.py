"""Product catalog endpoints, including admin-only writes."""

ADMIN = {"X-API-Key": "test-admin-key"}  # matches ADMIN_KEY in conftest.py

NEW_PRODUCT = {"sku": "TB-9001", "name": "Travel Backpack", "description": "Carry-on size.", "price": 59.5, "stock": 7}


def test_list_products_returns_seeded_catalog(client):
    products = client.get("/api/v1/products").json()
    assert len(products) == 8
    keyboard = next(p for p in products if p["sku"] == "KB-1001")
    assert keyboard["price"] == 89.99
    assert keyboard["in_stock"] is True
    webcam = next(p for p in products if p["sku"] == "WC-7001")
    assert webcam["in_stock"] is False


def test_search_by_name_or_sku(client):
    assert [p["sku"] for p in client.get("/api/v1/products", params={"q": "keyboard"}).json()] == ["KB-1001"]
    assert [p["sku"] for p in client.get("/api/v1/products", params={"q": "mn-2"}).json()] == ["MN-2001"]
    assert client.get("/api/v1/products", params={"q": "%"}).json() == []  # wildcards are escaped


def test_get_product(client):
    assert client.get("/api/v1/products/1").json()["sku"] == "KB-1001"
    missing = client.get("/api/v1/products/999")
    assert missing.status_code == 404
    assert missing.json() == {"error": "not_found", "message": "product 999 not found"}


def test_admin_disabled_without_key(make_client, seeded):
    client = make_client(admin_api_key=None)
    response = client.post("/api/v1/products", json=NEW_PRODUCT)
    assert response.status_code == 503
    assert response.json()["error"] == "admin_disabled"


def test_admin_requires_valid_key(client):
    assert client.post("/api/v1/products", json=NEW_PRODUCT).status_code == 401
    assert client.post("/api/v1/products", json=NEW_PRODUCT, headers={"X-API-Key": "wrong"}).status_code == 401


def test_create_product(client):
    response = client.post("/api/v1/products", json=NEW_PRODUCT, headers=ADMIN)
    assert response.status_code == 201
    body = response.json()
    assert body["sku"] == "TB-9001"
    assert body["price"] == 59.5
    assert client.get(f"/api/v1/products/{body['id']}").json()["name"] == "Travel Backpack"


def test_duplicate_sku_conflicts(client):
    duplicate = {**NEW_PRODUCT, "sku": "KB-1001"}
    response = client.post("/api/v1/products", json=duplicate, headers=ADMIN)
    assert response.status_code == 409
    assert response.json()["error"] == "conflict"


def test_create_product_validation(client):
    for bad in (
        {**NEW_PRODUCT, "price": -1},
        {**NEW_PRODUCT, "price": 1.234},
        {**NEW_PRODUCT, "sku": "lower-case"},
        {**NEW_PRODUCT, "name": ""},
        {**NEW_PRODUCT, "stock": -5},
        {**NEW_PRODUCT, "unexpected": "field"},
    ):
        response = client.post("/api/v1/products", json=bad, headers=ADMIN)
        assert response.status_code == 422, bad
        assert response.json()["error"] == "validation_failed"


def test_update_product(client):
    response = client.patch("/api/v1/products/1", json={"price": 79.99, "stock": 30}, headers=ADMIN)
    assert response.status_code == 200
    assert response.json()["price"] == 79.99
    assert response.json()["stock"] == 30
    assert response.json()["name"] == "Mechanical Keyboard"  # untouched fields stay


def test_update_requires_key_and_existing_product(client):
    assert client.patch("/api/v1/products/1", json={"stock": 1}).status_code == 401
    assert client.patch("/api/v1/products/999", json={"stock": 1}, headers=ADMIN).status_code == 404
