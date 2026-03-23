-- SQL Schema for 14-3 (Autonomous Supply Chain Agent)

-- 1. Enable Extensions
CREATE EXTENSION IF NOT EXISTS google_ml_integration CASCADE;
CREATE EXTENSION IF NOT EXISTS vector;

-- 2. Create tables
CREATE TABLE products (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT,
    stock_level INT,
    distribution_center TEXT,
    region TEXT,
    embedding vector(768)
);

CREATE TABLE shipments (
    shipment_id SERIAL PRIMARY KEY,
    product_id INT REFERENCES products(id),
    status TEXT,
    origin TEXT,
    destination TEXT,
    estimated_delivery TIMESTAMP
);

-- 3. Bulk insert sample data
INSERT INTO products (name, category, stock_level, distribution_center, region)
SELECT
    'Product ' || i,
    (ARRAY['Electronics', 'Clothing', 'Home', 'Toys'])[floor(random() * 4 + 1)],
    floor(random() * 1000),
    (ARRAY['Warehouse A', 'Warehouse B', 'Warehouse C'])[floor(random() * 3 + 1)],
    (ARRAY['North', 'South', 'East', 'West'])[floor(random() * 4 + 1)]
FROM generate_series(1, 49997) AS i;

-- 4. Test data
INSERT INTO products (id, name, category, stock_level, distribution_center, region)
VALUES (1000000, 'Solar Panel 200W', 'Energy', 500, 'Central Warehouse', 'Global');

INSERT INTO shipments (product_id, status, origin, destination, estimated_delivery)
VALUES (1000000, 'In Transit', 'Factory A', 'Customer B', NOW() + INTERVAL '5 days');

-- 5. Grant permissions for embeddings
GRANT EXECUTE ON FUNCTION embedding TO postgres;
