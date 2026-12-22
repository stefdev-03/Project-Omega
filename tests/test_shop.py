"""T03: shop routes with the database mocked."""
import importlib.util
import sys
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

SHOP = Path(__file__).resolve().parent.parent / "shop"
MUG = {"id": 1, "name": "Coffee <mug>", "description": "350 ml", "price": Decimal("9.95")}
LINE = {"name": "Coffee mug", "price": Decimal("9.95"), "quantity": 2, "subtotal": Decimal("19.90")}


class FakeDB:
    """Answers queries by the first `answers` key found in the SQL. An exception is raised."""

    def __init__(self):
        self.answers = {"FROM products WHERE": [MUG], "FROM products ORDER": [MUG], "FROM carts": [{"id": 7}],
                        "INTO carts": [{"id": 8}], "FROM cart_items": [LINE], "INTO orders": [{"id": 42}]}
        self.queries = []
        self.connections = 0
        self.down = False

    def connect(self):
        self.connections += 1
        if self.down:
            raise psycopg.OperationalError("connection refused")
        return self

    def __enter__(self): return self
    def __exit__(self, *exc): return False

    def execute(self, sql, params=()):
        self.queries.append((sql, params))
        self.rows = next((rows for key, rows in self.answers.items() if key in sql), [])
        if isinstance(self.rows, Exception):
            raise self.rows
        return self

    def fetchone(self): return self.rows[0] if self.rows else None
    def fetchall(self): return self.rows

    def params(self, part):
        return [p for sql, p in self.queries if part in sql]


@pytest.fixture
def shop(monkeypatch):
    spec = importlib.util.spec_from_file_location("shop_app", SHOP / "app.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "shop_app", module)   # Flask finds templates/ through sys.modules
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def fake(shop, monkeypatch):
    f = FakeDB()
    monkeypatch.setattr(shop, "connect", f.connect)
    return f


@pytest.fixture
def client(shop, fake):
    return shop.app.test_client()


def give_cart(client, cart_id=7):
    with client.session_transaction() as s:
        s["cart_id"] = cart_id


# ---------------------------------------------------------------- health / ready

def test_health_never_touches_the_db(client, fake):
    fake.down = True
    r = client.get("/health")
    assert (r.status_code, r.json) == (200, {"ok": True})
    assert fake.connections == 0


def test_ready(client, fake):
    assert client.get("/ready").status_code == 200
    fake.down = True
    r = client.get("/ready")
    assert r.status_code == 503 and r.json["ok"] is False


def test_ready_recovers_by_itself(client, fake):
    fake.down = True
    client.get("/ready")
    fake.down = False
    assert client.get("/ready").status_code == 200
    assert fake.connections == 2                      # a new connection per request


# ---------------------------------------------------------------- pages

def test_products_page_escapes_html(client):
    page = client.get("/").text
    assert "Coffee &lt;mug&gt;" in page and "9.95" in page


@pytest.mark.parametrize("method, url, data", [
    ("get", "/", None), ("get", "/cart", None), ("post", "/cart/add", {"product_id": 1}),
    ("post", "/order", {"customer_name": "Ann"})])
def test_db_down_gives_503_page(client, fake, method, url, data):
    fake.down = True
    r = getattr(client, method)(url, data=data)
    assert r.status_code == 503 and "temporarily unavailable" in r.text
    assert ("http-equiv" in r.text) == (method == "get")   # never auto-repeat a POST


def test_first_add_creates_a_cart(client, fake):
    r = client.post("/cart/add", data={"product_id": 1, "quantity": 3})
    assert r.status_code == 302
    assert fake.params("INTO cart_items") == [(8, 1, 3, 99)]
    with client.session_transaction() as s:
        assert s["cart_id"] == 8


def test_second_add_uses_the_same_cart(client, fake):
    give_cart(client)
    client.post("/cart/add", data={"product_id": 1})
    assert fake.params("INTO carts") == []
    assert fake.params("INTO cart_items") == [(7, 1, 1, 99)]


def test_add_starts_a_new_cart_when_the_old_one_is_gone(client, fake):
    """Already ordered, or lost when the db was restored from a backup."""
    give_cart(client)
    fake.answers["FROM carts"] = []
    client.post("/cart/add", data={"product_id": 1})
    assert fake.params("INTO cart_items") == [(8, 1, 1, 99)]


@pytest.mark.parametrize("data", [{}, {"product_id": "x"}, {"product_id": 1, "quantity": 0},
                                  {"product_id": 1, "quantity": 100}])
def test_add_rejects_bad_input(client, fake, data):
    assert client.post("/cart/add", data=data).status_code == 400
    assert fake.connections == 0


def test_add_unknown_product(client, fake):
    fake.answers["FROM products WHERE"] = []
    assert client.post("/cart/add", data={"product_id": 999}).status_code == 404


def test_cart_page(client):
    assert "empty" in client.get("/cart").text
    give_cart(client)
    assert "19.90" in client.get("/cart").text


# ---------------------------------------------------------------- orders

def test_order_saves_total_and_clears_the_cart(client, fake):
    give_cart(client)
    r = client.post("/order", data={"customer_name": " Ann "})
    assert r.status_code == 200 and "42" in r.text
    assert fake.params("INTO orders") == [(7, "Ann", Decimal("19.90"))]
    with client.session_transaction() as s:
        assert "cart_id" not in s


def test_order_needs_a_name_and_a_filled_cart(client, fake):
    give_cart(client)
    assert client.post("/order", data={"customer_name": " "}).status_code == 400
    fake.answers["FROM cart_items"] = []
    assert client.post("/order", data={"customer_name": "Ann"}).status_code == 302
    assert fake.params("INTO orders") == []


def test_double_click_does_not_crash(client, fake):
    give_cart(client)
    fake.answers["INTO orders"] = psycopg.errors.UniqueViolation("orders_cart_id_key")
    assert client.post("/order", data={"customer_name": "Ann"}).status_code == 302


# ---------------------------------------------------------------- service file

def test_service_leaves_healing_to_the_watchdog():
    unit = (SHOP / "shop.service").read_text(encoding="utf-8").splitlines()
    for line in ("Restart=no", "KillSignal=SIGKILL", "TimeoutStopSec=2"):
        assert line in unit
    assert any(line.startswith("ExecStart=") and "shop/app.py" in line for line in unit)
