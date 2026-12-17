import pytest

from examples import shop_app


@pytest.fixture(autouse=True)
def fast_inventory(monkeypatch):
    """Tests do not wait on the simulated inventory service unless they ask to."""
    monkeypatch.setattr(shop_app, "INVENTORY_LATENCY", 0.0)
    monkeypatch.setattr(shop_app, "BUGS", {"coupon": True, "qty": True})
    shop_app.carts.clear()
    yield
    shop_app.carts.clear()
