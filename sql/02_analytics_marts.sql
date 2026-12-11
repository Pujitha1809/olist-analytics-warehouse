-- 1. Monthly KPIs & Month-over-Month (MoM) Growth joined with dim_date
-- Scoped to 2017-01 through 2018-08 (complete operational months)
CREATE OR REPLACE TABLE analytics.mart_monthly_kpis AS
WITH monthly AS (
    SELECT
        fo.purchase_month,
        d.year,
        d.quarter,
        d.month_name,
        COUNT(DISTINCT fo.order_id) AS total_orders,
        COUNT(DISTINCT fo.customer_unique_id) AS active_customers,
        SUM(CASE WHEN d.is_weekend THEN 1 ELSE 0 END) AS weekend_orders,
        SUM(CASE WHEN NOT d.is_weekend THEN 1 ELSE 0 END) AS weekday_orders,
        ROUND(SUM(CASE WHEN d.is_weekend THEN 1 ELSE 0 END) * 100.0 / NULLIF(COUNT(DISTINCT fo.order_id), 0), 2) AS weekend_order_share_pct,
        ROUND(SUM(fo.total_payment_value), 2) AS total_revenue,
        ROUND(SUM(fo.total_item_price), 2) AS total_gmv,
        ROUND(SUM(fo.total_freight_value), 2) AS total_freight,
        ROUND(SUM(fo.total_payment_value) * 1.0 / NULLIF(COUNT(DISTINCT fo.order_id), 0), 2) AS avg_order_value,
        SUM(CASE WHEN fo.is_late_delivery = 1 THEN 1 ELSE 0 END) AS late_orders,
        COUNT(fo.is_late_delivery) AS delivered_with_sla_count,
        ROUND(AVG(fo.is_late_delivery) * 100, 2) AS late_delivery_pct,
        ROUND(AVG(fo.actual_delivery_days), 2) AS avg_delivery_days,
        COUNT(fo.avg_review_score) AS reviewed_orders,
        ROUND(AVG(fo.avg_review_score), 2) AS avg_review_score
    FROM analytics.fact_orders fo
    JOIN analytics.dim_date d ON fo.purchase_date_key = d.date_key
    WHERE fo.order_status = 'delivered'
      AND fo.purchase_month >= DATE '2017-01-01'
      AND fo.purchase_month <= DATE '2018-08-01'
    GROUP BY fo.purchase_month, d.year, d.quarter, d.month_name
)
SELECT
    *,
    ROUND(
        (total_revenue - LAG(total_revenue) OVER (ORDER BY purchase_month))
        / NULLIF(LAG(total_revenue) OVER (ORDER BY purchase_month), 0) * 100,
        2
    ) AS mom_revenue_growth_pct,
    ROUND(
        (total_orders - LAG(total_orders) OVER (ORDER BY purchase_month)) * 1.0
        / NULLIF(LAG(total_orders) OVER (ORDER BY purchase_month), 0) * 100,
        2
    ) AS mom_orders_growth_pct
FROM monthly
ORDER BY purchase_month;

-- 2. Monthly Cohort Retention Matrix
-- True first purchase month is computed across ALL delivered orders before filtering cohorts to 2017-01..2018-08
CREATE OR REPLACE TABLE analytics.mart_cohort_retention AS
WITH all_customer_cohorts AS (
    SELECT
        customer_unique_id,
        MIN(purchase_month) AS cohort_month
    FROM analytics.fact_orders
    WHERE order_status = 'delivered'
    GROUP BY customer_unique_id
),
customer_orders AS (
    SELECT
        fo.customer_unique_id,
        fo.purchase_month,
        c.cohort_month
    FROM analytics.fact_orders fo
    JOIN all_customer_cohorts c ON fo.customer_unique_id = c.customer_unique_id
    WHERE fo.order_status = 'delivered'
      AND c.cohort_month >= DATE '2017-01-01'
      AND c.cohort_month <= DATE '2018-08-01'
      AND fo.purchase_month >= DATE '2017-01-01'
      AND fo.purchase_month <= DATE '2018-08-01'
),
cohort_activity AS (
    SELECT
        cohort_month,
        DATE_DIFF('month', cohort_month, purchase_month) AS month_number,
        COUNT(DISTINCT customer_unique_id) AS retained_customers
    FROM customer_orders
    GROUP BY cohort_month, month_number
),
cohort_sizes AS (
    SELECT
        cohort_month,
        retained_customers AS cohort_size
    FROM cohort_activity
    WHERE month_number = 0
)
SELECT
    a.cohort_month,
    STRFTIME(a.cohort_month, '%Y-%m') AS cohort_label,
    a.month_number,
    s.cohort_size,
    a.retained_customers,
    ROUND(a.retained_customers * 100.0 / s.cohort_size, 2) AS retention_rate_pct
FROM cohort_activity a
JOIN cohort_sizes s ON a.cohort_month = s.cohort_month
ORDER BY a.cohort_month, a.month_number;

-- 3. RFM (Recency, Frequency, Monetary) Customer Segmentation
-- Deterministic NTILE(5) for R and M; rule-based F score due to 97% single-order skew
CREATE OR REPLACE TABLE analytics.mart_rfm_segments AS
WITH max_date AS (
    SELECT MAX(purchase_ts) AS ref_date
    FROM analytics.fact_orders
    WHERE order_status = 'delivered'
),
customer_metrics AS (
    SELECT
        f.customer_unique_id,
        DATE_DIFF('day', MAX(f.purchase_ts), (SELECT ref_date FROM max_date)) AS recency_days,
        COUNT(DISTINCT f.order_id) AS frequency,
        ROUND(SUM(f.total_payment_value), 2) AS monetary,
        ROUND(AVG(f.avg_review_score), 2) AS avg_review_score,
        SUM(COALESCE(f.is_late_delivery, 0)) AS late_orders
    FROM analytics.fact_orders f
    WHERE f.order_status = 'delivered'
    GROUP BY f.customer_unique_id
),
rfm_scores AS (
    SELECT
        *,
        NTILE(5) OVER (ORDER BY recency_days DESC, customer_unique_id ASC) AS r_score,
        CASE
            WHEN frequency >= 3 THEN 5
            WHEN frequency = 2 THEN 3
            ELSE 1
        END AS f_score,
        NTILE(5) OVER (ORDER BY monetary ASC, customer_unique_id ASC) AS m_score
    FROM customer_metrics
)
SELECT
    *,
    CASE
        WHEN r_score >= 4 AND m_score >= 4 THEN 'Champions'
        WHEN r_score >= 3 AND m_score >= 3 THEN 'Loyal / Potential'
        WHEN r_score <= 2 AND m_score >= 4 THEN 'At-Risk VIPs'
        WHEN r_score <= 2 AND m_score <= 2 THEN 'Hibernating'
        ELSE 'Regular'
    END AS customer_segment
FROM rfm_scores;

-- 4. Delivery Delay vs. Review Score & Revenue Association
CREATE OR REPLACE TABLE analytics.mart_delivery_impact AS
SELECT
    CASE
        WHEN delivery_delay_days <= -3 THEN '1. Early (>3 days)'
        WHEN delivery_delay_days <= 0 THEN '2. On-Time'
        WHEN delivery_delay_days <= 3 THEN '3. Late (1-3 days)'
        WHEN delivery_delay_days <= 7 THEN '4. Late (4-7 days)'
        ELSE '5. Severely Late (>7 days)'
    END AS delivery_bucket,
    COUNT(DISTINCT order_id) AS total_orders,
    ROUND(COUNT(DISTINCT order_id) * 100.0 / SUM(COUNT(DISTINCT order_id)) OVER (), 2) AS order_share_pct,
    ROUND(SUM(total_payment_value), 2) AS total_revenue,
    ROUND(AVG(actual_delivery_days), 1) AS avg_delivery_days,
    ROUND(AVG(avg_review_score), 2) AS avg_review_score,
    ROUND(
        SUM(CASE WHEN avg_review_score <= 2 THEN 1 ELSE 0 END) * 100.0
        / NULLIF(COUNT(avg_review_score), 0),
        2
    ) AS low_rating_pct
FROM analytics.fact_orders
WHERE order_status = 'delivered'
  AND delivery_delay_days IS NOT NULL
GROUP BY delivery_bucket
ORDER BY delivery_bucket;

-- 5. Delivery Delay vs. Review Score by Customer State (Confounder Check)
CREATE OR REPLACE TABLE analytics.mart_delivery_impact_by_state AS
SELECT
    customer_state,
    CASE
        WHEN delivery_delay_days <= -3 THEN '1. Early (>3 days)'
        WHEN delivery_delay_days <= 0 THEN '2. On-Time'
        WHEN delivery_delay_days <= 3 THEN '3. Late (1-3 days)'
        WHEN delivery_delay_days <= 7 THEN '4. Late (4-7 days)'
        ELSE '5. Severely Late (>7 days)'
    END AS delivery_bucket,
    COUNT(DISTINCT order_id) AS total_orders,
    SUM(COUNT(DISTINCT order_id)) OVER (PARTITION BY customer_state) AS state_total_orders,
    ROUND(AVG(avg_review_score), 2) AS avg_review_score,
    ROUND(
        SUM(CASE WHEN avg_review_score <= 2 THEN 1 ELSE 0 END) * 100.0
        / NULLIF(COUNT(avg_review_score), 0),
        2
    ) AS low_rating_pct
FROM analytics.fact_orders
WHERE order_status = 'delivered'
  AND delivery_delay_days IS NOT NULL
GROUP BY customer_state, delivery_bucket
ORDER BY state_total_orders DESC, customer_state, delivery_bucket;

-- 6. Product Category Performance (Item-level star join with dim_products & fact_orders)
CREATE OR REPLACE TABLE analytics.mart_category_performance AS
WITH category_metrics AS (
    SELECT
        p.category_english,
        COUNT(DISTINCT oi.order_id) AS total_orders,
        COUNT(*) AS total_items,
        ROUND(SUM(oi.item_price), 2) AS total_gmv,
        ROUND(SUM(oi.freight_value), 2) AS total_freight,
        ROUND(SUM(oi.total_item_value), 2) AS total_revenue,
        ROUND(AVG(oi.item_price), 2) AS avg_item_price,
        ROUND(SUM(oi.freight_value) * 100.0 / NULLIF(SUM(oi.item_price), 0), 2) AS freight_to_price_pct,
        ROUND(AVG(fo.avg_review_score), 2) AS avg_review_score,
        ROUND(AVG(fo.is_late_delivery) * 100, 2) AS late_delivery_pct
    FROM analytics.fact_order_items oi
    JOIN analytics.fact_orders fo ON oi.order_id = fo.order_id
    JOIN analytics.dim_products p ON oi.product_id = p.product_id
    WHERE fo.order_status = 'delivered'
    GROUP BY p.category_english
)
SELECT
    *,
    ROUND(total_revenue * 100.0 / SUM(total_revenue) OVER (), 2) AS revenue_share_pct,
    RANK() OVER (ORDER BY total_revenue DESC) AS revenue_rank
FROM category_metrics
ORDER BY total_revenue DESC;

-- 7. State-Level Logistics & Revenue Performance (joins fact_orders & dim_geolocation)
CREATE OR REPLACE TABLE analytics.mart_state_logistics AS
WITH state_coords AS (
    SELECT
        state,
        MEDIAN(lat) AS state_lat,
        MEDIAN(lng) AS state_lng
    FROM analytics.dim_geolocation
    GROUP BY state
)
SELECT
    fo.customer_state AS state,
    sc.state_lat,
    sc.state_lng,
    COUNT(DISTINCT fo.order_id) AS total_orders,
    COUNT(DISTINCT fo.customer_unique_id) AS unique_customers,
    ROUND(SUM(fo.total_payment_value), 2) AS total_revenue,
    ROUND(SUM(fo.total_payment_value) * 1.0 / NULLIF(COUNT(DISTINCT fo.order_id), 0), 2) AS avg_order_value,
    ROUND(AVG(fo.total_freight_value), 2) AS avg_freight_value,
    ROUND(AVG(fo.actual_delivery_days), 1) AS avg_delivery_days,
    ROUND(MEDIAN(fo.actual_delivery_days), 1) AS median_delivery_days,
    ROUND(AVG(fo.is_late_delivery) * 100, 2) AS late_delivery_pct,
    ROUND(AVG(fo.avg_review_score), 2) AS avg_review_score
FROM analytics.fact_orders fo
LEFT JOIN state_coords sc ON fo.customer_state = sc.state
WHERE fo.order_status = 'delivered'
GROUP BY fo.customer_state, sc.state_lat, sc.state_lng
ORDER BY total_revenue DESC;
