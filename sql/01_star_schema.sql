CREATE SCHEMA IF NOT EXISTS analytics;

-- 1. Dimension: Customers (preserves customer_unique_id for true person-level tracking)
CREATE OR REPLACE TABLE analytics.dim_customers AS
SELECT
    customer_id,
    customer_unique_id,
    TRIM(CAST(customer_zip_code_prefix AS VARCHAR)) AS zip_code,
    UPPER(TRIM(customer_city)) AS city,
    UPPER(TRIM(customer_state)) AS state
FROM raw.customers;

-- 2. Dimension: Sellers (fulfillment partner geography)
CREATE OR REPLACE TABLE analytics.dim_sellers AS
SELECT
    seller_id,
    TRIM(CAST(seller_zip_code_prefix AS VARCHAR)) AS zip_code,
    UPPER(TRIM(seller_city)) AS city,
    UPPER(TRIM(seller_state)) AS state
FROM raw.sellers;

-- 3. Dimension: Products (English categories with fallback for unmapped Portuguese names)
CREATE OR REPLACE TABLE analytics.dim_products AS
SELECT
    p.product_id,
    COALESCE(p.product_category_name, 'unknown') AS category_portuguese,
    CASE
        WHEN t.product_category_name_english IS NOT NULL THEN t.product_category_name_english
        WHEN p.product_category_name = 'pc_gamer' THEN 'pc_gamer'
        WHEN p.product_category_name = 'portateis_cozinha_e_preparadores_de_alimentos' THEN 'small_kitchen_appliances'
        WHEN p.product_category_name IS NOT NULL THEN p.product_category_name
        ELSE 'unknown'
    END AS category_english,
    CAST(p.product_photos_qty AS INTEGER) AS product_photos_qty,
    CAST(p.product_weight_g AS DOUBLE) AS product_weight_g,
    CAST(p.product_length_cm AS DOUBLE) AS product_length_cm,
    CAST(p.product_height_cm AS DOUBLE) AS product_height_cm,
    CAST(p.product_width_cm AS DOUBLE) AS product_width_cm,
    CAST(p.product_length_cm * p.product_height_cm * p.product_width_cm AS DOUBLE) AS product_volume_cm3
FROM raw.products p
LEFT JOIN raw.category_translation t
    ON p.product_category_name = t.product_category_name;

-- 4. Dimension: Geolocation (deduplicated at zip_code prefix grain using median coordinates)
CREATE OR REPLACE TABLE analytics.dim_geolocation AS
SELECT
    TRIM(CAST(geolocation_zip_code_prefix AS VARCHAR)) AS zip_code,
    MEDIAN(geolocation_lat) AS lat,
    MEDIAN(geolocation_lng) AS lng,
    MODE(UPPER(TRIM(geolocation_city))) AS city,
    MODE(UPPER(TRIM(geolocation_state))) AS state
FROM raw.geolocation
WHERE geolocation_lat BETWEEN -35.0 AND 6.0
  AND geolocation_lng BETWEEN -75.0 AND -30.0
GROUP BY TRIM(CAST(geolocation_zip_code_prefix AS VARCHAR));

-- 5. Dimension: Calendar Date (2016-2018 daily grain)
CREATE OR REPLACE TABLE analytics.dim_date AS
SELECT
    d::DATE AS date_key,
    EXTRACT(YEAR FROM d)::INTEGER AS year,
    EXTRACT(QUARTER FROM d)::INTEGER AS quarter,
    EXTRACT(MONTH FROM d)::INTEGER AS month,
    STRFTIME(d, '%b') AS month_name,
    DATE_TRUNC('month', d)::DATE AS year_month,
    EXTRACT(ISODOW FROM d)::INTEGER AS day_of_week,
    STRFTIME(d, '%a') AS day_name,
    CASE WHEN EXTRACT(ISODOW FROM d) IN (6, 7) THEN TRUE ELSE FALSE END AS is_weekend
FROM GENERATE_SERIES(DATE '2016-01-01', DATE '2018-12-31', INTERVAL 1 DAY) AS t(d);

-- 6. Fact: Order Items (item-level grain for category, freight, date & seller analysis)
CREATE OR REPLACE TABLE analytics.fact_order_items AS
SELECT
    oi.order_id,
    CAST(oi.order_item_id AS INTEGER) AS order_item_id,
    oi.product_id,
    oi.seller_id,
    CAST(o.order_purchase_timestamp AS DATE) AS purchase_date_key,
    CAST(oi.shipping_limit_date AS TIMESTAMP) AS shipping_limit_ts,
    CAST(oi.price AS DOUBLE) AS item_price,
    CAST(oi.freight_value AS DOUBLE) AS freight_value,
    CAST(oi.price + oi.freight_value AS DOUBLE) AS total_item_value
FROM raw.order_items oi
LEFT JOIN raw.orders o
    ON oi.order_id = o.order_id;

-- 7. Fact: Orders (order-level grain; payments & reviews pre-aggregated to prevent fan-out)
CREATE OR REPLACE TABLE analytics.fact_orders AS
WITH item_agg AS (
    SELECT
        order_id,
        COUNT(*) AS item_count,
        SUM(price) AS total_item_price,
        SUM(freight_value) AS total_freight_value
    FROM raw.order_items
    GROUP BY order_id
),
payment_agg AS (
    SELECT
        order_id,
        SUM(payment_value) AS total_payment_value,
        MAX(payment_installments) AS max_installments,
        STRING_AGG(DISTINCT payment_type, ', ' ORDER BY payment_type) AS payment_types
    FROM raw.order_payments
    GROUP BY order_id
),
review_agg AS (
    SELECT
        order_id,
        AVG(review_score) AS avg_review_score,
        COUNT(*) AS review_count
    FROM raw.order_reviews
    GROUP BY order_id
)
SELECT
    o.order_id,
    o.customer_id,
    c.customer_unique_id,
    c.state AS customer_state,
    o.order_status,
    CAST(o.order_purchase_timestamp AS TIMESTAMP) AS purchase_ts,
    CAST(o.order_purchase_timestamp AS DATE) AS purchase_date_key,
    DATE_TRUNC('month', CAST(o.order_purchase_timestamp AS TIMESTAMP))::DATE AS purchase_month,
    CAST(o.order_approved_at AS TIMESTAMP) AS approved_ts,
    CAST(o.order_delivered_carrier_date AS TIMESTAMP) AS delivered_carrier_ts,
    CAST(o.order_delivered_customer_date AS TIMESTAMP) AS delivered_ts,
    CAST(o.order_estimated_delivery_date AS TIMESTAMP) AS estimated_delivery_ts,
    -- Delivery & SLA metrics (calendar-date comparison aligns is_late_delivery with delivery_delay_days)
    DATE_DIFF('day', CAST(o.order_purchase_timestamp AS DATE), CAST(o.order_delivered_customer_date AS DATE)) AS actual_delivery_days,
    DATE_DIFF('day', CAST(o.order_estimated_delivery_date AS DATE), CAST(o.order_delivered_customer_date AS DATE)) AS delivery_delay_days,
    CASE
        WHEN o.order_delivered_customer_date IS NULL OR o.order_estimated_delivery_date IS NULL THEN NULL
        WHEN CAST(o.order_delivered_customer_date AS DATE) > CAST(o.order_estimated_delivery_date AS DATE) THEN 1
        ELSE 0
    END AS is_late_delivery,
    -- Financials & Reviews
    COALESCE(i.item_count, 0) AS item_count,
    COALESCE(i.total_item_price, 0.0) AS total_item_price,
    COALESCE(i.total_freight_value, 0.0) AS total_freight_value,
    COALESCE(p.total_payment_value, 0.0) AS total_payment_value,
    COALESCE(p.max_installments, 0) AS max_installments,
    p.payment_types,
    r.avg_review_score,
    COALESCE(r.review_count, 0) AS review_count
FROM raw.orders o
LEFT JOIN analytics.dim_customers c ON o.customer_id = c.customer_id
LEFT JOIN item_agg i ON o.order_id = i.order_id
LEFT JOIN payment_agg p ON o.order_id = p.order_id
LEFT JOIN review_agg r ON o.order_id = r.order_id;
