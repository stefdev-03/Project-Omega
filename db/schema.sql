-- Shop database (task T04). Contract: PLAN.md §6b. Safe to run more than once.
-- Applied by db/setup.sh as user `omega`, so `omega` owns the tables.

CREATE TABLE IF NOT EXISTS products (
  id          SERIAL PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,
  description TEXT NOT NULL DEFAULT '',
  price       NUMERIC(10,2) NOT NULL CHECK (price >= 0)
);

CREATE TABLE IF NOT EXISTS carts (
  id          SERIAL PRIMARY KEY,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS cart_items (
  cart_id     INTEGER NOT NULL REFERENCES carts(id) ON DELETE CASCADE,
  product_id  INTEGER NOT NULL REFERENCES products(id),
  quantity    INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
  PRIMARY KEY (cart_id, product_id)
);

-- An order is a checked-out cart: its lines stay in cart_items.
-- UNIQUE cart_id means a double click cannot order the same cart twice.
CREATE TABLE IF NOT EXISTS orders (
  id            SERIAL PRIMARY KEY,
  cart_id       INTEGER NOT NULL UNIQUE REFERENCES carts(id),
  customer_name TEXT NOT NULL,
  total         NUMERIC(10,2) NOT NULL CHECK (total >= 0),
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
