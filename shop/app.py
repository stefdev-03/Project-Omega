"""The Ωmega web shop (task T03). Runs INSIDE the `web` container.

    python3 shop/app.py        # http://0.0.0.0:8080

Database settings come from the environment (defaults match PLAN.md §4 and §6b):
DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD. SHOP_SECRET signs the cart cookie.

Every request opens its own database connection, so the shop works again by
itself as soon as the db container is back. GET /health never touches the
database: a db problem must not make the watchdog repair `web` (PLAN §2 #3).

Keep this file's path ending in `shop/app.py`: simulate.py finds the process
with `pkill -f shop/app.py` (PLAN §11).
"""
from __future__ import annotations

import os

import psycopg
from flask import Flask, abort, redirect, render_template, request, session, url_for
from psycopg.rows import dict_row

CONNECT_TIMEOUT_S = 2
MAX_QUANTITY = 99

app = Flask(__name__)
app.secret_key = os.environ.get("SHOP_SECRET", "omega-demo-only")
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"


def connect():
    """New connection. Used as `with connect() as conn`: commits, or rolls back on error, then closes."""
    env = os.environ.get
    return psycopg.connect(host=env("DB_HOST", "10.10.10.20"), port=env("DB_PORT", "5432"),
                           dbname=env("DB_NAME", "omega"), user=env("DB_USER", "omega"),
                           password=env("DB_PASSWORD", "omega"),
                           connect_timeout=CONNECT_TIMEOUT_S, row_factory=dict_row)


# ---------------------------------------------------------------- cart helpers

def open_cart(conn) -> int | None:
    """This visitor's cart id, or None if there is none, it was already ordered,
    or it disappeared because the database was restored from an older backup."""
    cart_id = session.get("cart_id")
    if cart_id is None:
        return None
    row = conn.execute("SELECT id FROM carts c WHERE id = %s"
                       " AND NOT EXISTS (SELECT 1 FROM orders o WHERE o.cart_id = c.id)",
                       (cart_id,)).fetchone()
    return row["id"] if row else None


def cart_lines(conn, cart_id: int | None) -> tuple[list[dict], object]:
    """(lines, total) of a cart."""
    if cart_id is None:
        return [], 0
    lines = conn.execute("SELECT p.name, p.price, i.quantity, p.price * i.quantity AS subtotal"
                         " FROM cart_items i JOIN products p ON p.id = i.product_id"
                         " WHERE i.cart_id = %s ORDER BY p.id", (cart_id,)).fetchall()
    return lines, sum(line["subtotal"] for line in lines)


# ---------------------------------------------------------------- pages

@app.get("/")
def index():
    with connect() as conn:
        products = conn.execute("SELECT id, name, description, price FROM products ORDER BY id").fetchall()
    return render_template("index.html", products=products, added=request.args.get("added", type=int))


@app.post("/cart/add")
def add_to_cart():
    product_id = request.form.get("product_id", type=int)
    quantity = request.form.get("quantity", default=1, type=int)
    if product_id is None or not 1 <= quantity <= MAX_QUANTITY:
        abort(400)
    with connect() as conn:
        if conn.execute("SELECT id FROM products WHERE id = %s", (product_id,)).fetchone() is None:
            abort(404)
        cart_id = open_cart(conn)
        if cart_id is None:
            cart_id = conn.execute("INSERT INTO carts DEFAULT VALUES RETURNING id").fetchone()["id"]
        conn.execute("INSERT INTO cart_items (cart_id, product_id, quantity) VALUES (%s, %s, %s)"
                     " ON CONFLICT (cart_id, product_id) DO UPDATE"
                     " SET quantity = LEAST(cart_items.quantity + EXCLUDED.quantity, %s)",
                     (cart_id, product_id, quantity, MAX_QUANTITY))
    session["cart_id"] = cart_id
    return redirect(url_for("index", added=product_id))


@app.get("/cart")
def view_cart():
    with connect() as conn:
        lines, total = cart_lines(conn, open_cart(conn))
    return render_template("cart.html", lines=lines, total=total)


@app.post("/order")
def place_order():
    name = request.form.get("customer_name", "").strip()[:100]
    if not name:
        abort(400)
    try:
        with connect() as conn:
            cart_id = open_cart(conn)
            lines, total = cart_lines(conn, cart_id)
            if not lines:
                return redirect(url_for("view_cart"))
            order = conn.execute("INSERT INTO orders (cart_id, customer_name, total)"
                                 " VALUES (%s, %s, %s) RETURNING id", (cart_id, name, total)).fetchone()
    except psycopg.errors.UniqueViolation:   # double click: the first request already ordered this cart
        return redirect(url_for("view_cart"))
    session.pop("cart_id", None)             # orders.cart_id is unique: the next order needs a new cart
    return render_template("order.html", order_id=order["id"], name=name, lines=lines, total=total)


@app.errorhandler(psycopg.OperationalError)
def database_down(error):
    app.logger.error("database error: %s", error)
    return render_template("unavailable.html", retry=request.method == "GET"), 503


# ---------------------------------------------------------------- checks

@app.get("/health")
def health():
    """The process is alive. The watchdog uses this one."""
    return {"ok": True}


@app.get("/ready")
def ready():
    """The shop and its database both work."""
    try:
        with connect() as conn:
            conn.execute("SELECT 1")
    except psycopg.Error as e:
        app.logger.error("not ready: %s", e)
        return {"ok": False, "error": "database unavailable"}, 503
    return {"ok": True}


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, threaded=True)
