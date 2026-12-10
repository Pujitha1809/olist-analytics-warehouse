CREATE SCHEMA IF NOT EXISTS analytics;

-- 1. Dimension: Customers (using customer_unique_id for true person-level tracking)
CREATE OR REPLACE TABLE analytics.dim_customers AS
SELECT
    customer_id,
    customer_unique_id,
    customer_zip_code_prefix AS zip_code,
    UPPER(TRIM(customer_city)) AS city,
    UPPER(TRIM(customer_state)) AS state
FROM raw.customers;

-- 2. Dimension: Products (translated to English categories)
CREATE OR REPLACE TABLE analytics.dim_products AS
SELECT
    p.product_id,
    COALESCE(t.product_category_name_english, p.product_category_name, 'unknown') AS category_english,
    p.product_weight_g,
    p.product_length_cm,
    p.product_height_cm,
    p.product_width_cm
FROM raw.products p
LEFT JOIN raw.category_translation t
    ON p.product_category_name = t.product_category_name;

-- 3. Fact: Order Items (item-level grain for category & seller analysis)
CREATE OR REPLACE TABLE analytics.fact_order_items AS
SELECT
    oi.order_id,
    oi.order_item_id,
    oi.product_id,
    oi.seller_id,
    CAST(oi.price AS DOUBLE) AS item_price,
    CAST(oi.freight_value AS DOUBLE) AS freight_value,
    CAST(oi.price + oi.freight_value AS DOUBLE) AS total_item_value
FROM raw.order_items oi;

-- 4. Fact: Orders (order-level grain, pre-aggregated to prevent fan-out)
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
        STRING_AGG(DISTINCT payment_type, ', ') AS payment_types
    FROM raw.order_payments
    GROUP BY order_id
),
review_agg AS (
    SELECT
        order_id,
        AVG(review_score) AS avg_review_score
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
    DATE_TRUNC('month', CAST(o.order_purchase_timestamp AS TIMESTAMP)) AS purchase_month,
    CAST(o.order_delivered_customer_date AS TIMESTAMP) AS delivered_ts,
    CAST(o.order_estimated_delivery_date AS TIMESTAMP) AS estimated_delivery_ts,
    -- Delivery metrics
    DATE_DIFF('day', CAST(o.order_purchase_timestamp AS TIMESTAMP), CAST(o.order_delivered_customer_date AS TIMESTAMP)) AS actual_delivery_days,
    DATE_DIFF('day', CAST(o.order_estimated_delivery_date AS TIMESTAMP), CAST(o.order_delivered_customer_date AS TIMESTAMP)) AS delivery_delay_days,
    CASE
        WHEN o.order_delivered_customer_date IS NULL THEN NULL
        WHEN CAST(o.order_delivered_customer_date AS TIMESTAMP) > CAST(o.order_estimated_delivery_date AS TIMESTAMP) THEN 1
        ELSE 0
    END AS is_late_delivery,
    -- Financials & Reviews
    COALESCE(i.item_count, 0) AS item_count,
    COALESCE(i.total_item_price, 0.0) AS total_item_price,
    COALESCE(i.total_freight_value, 0.0) AS total_freight_value,
    COALESCE(p.total_payment_value, 0.0) AS total_payment_value,
    p.payment_types,
    r.avg_review_score
FROM raw.orders o
LEFT JOIN analytics.dim_customers c ON o.customer_id = c.customer_id
LEFT JOIN item_agg i ON o.order_id = i.order_id
LEFT JOIN payment_agg p ON o.order_id = p.order_id
LEFT JOIN review_agg r ON o.order_id = r.order_id;