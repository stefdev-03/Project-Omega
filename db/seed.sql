-- Demo products (task T04). Safe to run more than once: existing names are kept.
INSERT INTO products (name, description, price) VALUES
  ('Coffee mug',         'Ceramic, 350 ml',                        9.95),
  ('T-shirt',            'Black cotton with the Omega logo',      19.95),
  ('Hoodie',             'Warm, with a front pocket',             39.95),
  ('Sticker pack',       '10 vinyl laptop stickers',               4.50),
  ('Notebook',           'A5, dotted, 120 pages',                  7.25),
  ('Water bottle',       'Stainless steel, 500 ml',               14.95),
  ('Mouse pad',          'Non-slip, 30 x 25 cm',                   8.50),
  ('USB-C cable',        'Braided, 2 m',                          11.95),
  ('Mechanical keyboard','Compact, brown switches',               69.00),
  ('Backpack',           '20 litres, with a laptop sleeve',       49.95)
ON CONFLICT (name) DO NOTHING;
