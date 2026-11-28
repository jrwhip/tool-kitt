from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _quote(items, promo_code=None):
    body = {"items": items}
    if promo_code is not None:
        body["promo_code"] = promo_code
    return client.post("/quotes", json=body)


def test_quote_without_promo_returns_200_with_standard_shipping():
    response = _quote([{"sku": "MUG", "unit_price_cents": 1200, "quantity": 2}])

    assert response.status_code == 200
    assert response.json() == {
        "subtotal_cents": 2400,
        "bulk_discount_cents": 0,
        "promo_discount_cents": 0,
        "shipping_cents": 799,
        "total_cents": 3199,
        "applied_promo": None,
    }


def test_quote_with_save10_applies_ten_percent():
    response = _quote([{"sku": "LAMP", "unit_price_cents": 6000, "quantity": 1}], "SAVE10")

    assert response.status_code == 200
    body = response.json()
    assert body["promo_discount_cents"] == 600
    assert body["applied_promo"] == "SAVE10"


def test_quote_with_large_cart_ships_free():
    response = _quote([{"sku": "DESK", "unit_price_cents": 9000, "quantity": 1}])

    assert response.status_code == 200
    assert response.json()["shipping_cents"] == 0


def test_quote_with_unknown_promo_returns_400():
    response = _quote([{"sku": "MUG", "unit_price_cents": 1200, "quantity": 1}], "BOGUS")

    assert response.status_code == 400


def test_quote_with_zero_quantity_returns_422():
    response = _quote([{"sku": "MUG", "unit_price_cents": 1200, "quantity": 0}])

    assert response.status_code == 422
