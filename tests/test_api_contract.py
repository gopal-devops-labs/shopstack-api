"""The API keeps its published contract (provider side of contract testing).

- contract/openapi.json must match the code, so contract changes are reviewed as diffs.
- Real responses from the real API must validate against that document, including
  error responses, so consumers can rely on the documented shapes.
"""

import json
from pathlib import Path

import pytest
from openapi_contract import ContractViolation, OpenApiContract

from shopstack_api.contract import openapi_json

ADMIN = {"X-API-Key": "test-admin-key"}  # matches ADMIN_KEY in conftest.py
CONTRACT_FILE = Path(__file__).resolve().parents[1] / "contract" / "openapi.json"


@pytest.fixture(scope="module")
def contract() -> OpenApiContract:
    return OpenApiContract(json.loads(CONTRACT_FILE.read_text()))


def test_committed_contract_matches_the_code():
    assert CONTRACT_FILE.read_text() == openapi_json(), (
        "contract/openapi.json is out of date. Run `make contract`, review the diff, "
        "and treat removed or changed fields as breaking changes for API consumers."
    )


def test_contract_documents_the_real_error_shapes(contract):
    schemas = contract.document["components"]["schemas"]
    assert "HTTPValidationError" not in schemas  # FastAPI's default 422 body is not what we send
    assert {"ErrorOut", "ValidationErrorOut", "InsufficientStockOut"} <= set(schemas)


def call(client, contract, method, path, *, params=None, json_body=None, headers=None):
    contract.check_request(method, path, params, json_body)
    response = client.request(method, path, params=params, json=json_body, headers=headers)
    contract.check_response(method, path, response.status_code, response.json())
    return response


def test_real_responses_match_the_contract(client, contract):
    products = call(client, contract, "GET", "/api/v1/products").json()
    assert len(products) == 8
    call(client, contract, "GET", "/api/v1/products", params={"q": "lamp"})
    assert call(client, contract, "GET", "/api/v1/products/1").status_code == 200
    assert call(client, contract, "GET", "/api/v1/products/999").status_code == 404

    order = {"customer_email": "pat@example.com", "items": [{"product_id": 1, "quantity": 2}]}
    created = call(client, contract, "POST", "/api/v1/orders", json_body=order)
    assert created.status_code == 201
    assert call(client, contract, "GET", f"/api/v1/orders/{created.json()['id']}").status_code == 200
    assert call(client, contract, "GET", "/api/v1/orders", params={"email": "pat@example.com"}).status_code == 200

    too_many = {"customer_email": "pat@example.com", "items": [{"product_id": 6, "quantity": 5}]}
    assert call(client, contract, "POST", "/api/v1/orders", json_body=too_many).status_code == 409
    bad_email = {"customer_email": "nope", "items": [{"product_id": 1, "quantity": 1}]}
    assert call(client, contract, "POST", "/api/v1/orders", json_body=bad_email).status_code == 422
    assert call(client, contract, "GET", "/api/v1/orders", params={"email": "x"}).status_code == 422


def test_admin_responses_match_the_contract(client, contract):
    body = {"sku": "TB-9001", "name": "Travel Backpack", "price": 59.5, "stock": 7}
    assert call(client, contract, "POST", "/api/v1/products", json_body=body, headers=ADMIN).status_code == 201
    assert call(client, contract, "POST", "/api/v1/products", json_body=body, headers=ADMIN).status_code == 409
    assert call(client, contract, "POST", "/api/v1/products", json_body=body).status_code == 401
    assert (
        call(client, contract, "PATCH", "/api/v1/products/1", json_body={"stock": 3}, headers=ADMIN).status_code == 200
    )
    assert call(client, contract, "PATCH", "/api/v1/products/1", json_body={}, headers=ADMIN).status_code == 422


def test_chaos_503_matches_the_contract(make_client, seeded, contract):
    client = make_client(chaos_error_rate=1.0)
    assert call(client, contract, "GET", "/api/v1/products").status_code == 503


def test_checker_catches_drift(contract):
    """The checker itself works: a response that breaks the contract is reported."""
    good = {"id": 1, "sku": "KB-1001", "name": "K", "description": "", "price": 1.0, "stock": 1, "in_stock": True,
            "created_at": "2026-11-16T00:00:00Z", "updated_at": "2026-11-16T00:00:00Z"}  # fmt: skip
    contract.check_response("GET", "/api/v1/products/1", 200, good)
    with pytest.raises(ContractViolation, match="price"):
        contract.check_response("GET", "/api/v1/products/1", 200, {**good, "price": "1.00"})
    with pytest.raises(ContractViolation, match="not in the contract"):
        contract.check_response("GET", "/api/v1/products/1", 418, {})
    with pytest.raises(ContractViolation, match="path not in contract"):
        contract.check_request("GET", "/api/v2/products")
