import pytest

from examples import shop_app, ticket_app
from ghostbug.dashboard import guard

guard.LOCAL_HOSTS.add("testserver")  # the name TestClient uses for the app


@pytest.fixture(autouse=True)
def fresh_demo_apps(monkeypatch):
    """Tests do not wait on the simulated slow services unless they ask to, and start with every bug on."""
    monkeypatch.setattr(shop_app, "INVENTORY_LATENCY", 0.0)
    monkeypatch.setattr(shop_app, "BUGS", {"coupon": True, "qty": True})
    monkeypatch.setattr(ticket_app, "PAYMENT_LATENCY", 0.0)
    monkeypatch.setattr(ticket_app, "BUGS", {"seat": True, "receipt": True})
    shop_app.carts.clear()
    yield
    shop_app.carts.clear()
