-- 1. Monthly KPIs & Month-over-Month (MoM) Growth using LAG()
CREATE OR REPLACE TABLE analytics.mart_monthly_kpis AS
WITH monthly AS (
    SELECT
        purchase_month,
        COUNT(DISTINCT order_id) AS total_orders,
        COUNT(DISTINCT customer_unique_id) AS active_customers,
        ROUND(SUM(total_payment_value), 2) AS total_revenue,
        ROUND(AVG(total_payment_value), 2) AS avg_order_value,
        ROUND(AVG(is_late_delivery) * 100, 2) AS late_delivery_pct,
        ROUND(AVG(avg_review_score), 2) AS avg_review_score
    FROM analytics.fact_orders
    WHERE order_status = 'delivered'
      AND purchase_month >= '2017-01-01'
      AND purchase_month <= '2018-08-01'
    GROUP BY purchase_month
)
SELECT
    *,
    ROUND(
        (total_revenue - LAG(total_revenue) OVER (ORDER BY purchase_month))
        / NULLIF(LAG(total_revenue) OVER (ORDER BY purchase_month), 0) * 100,
        2
    ) AS mom_revenue_growth_pct
FROM monthly
ORDER BY purchase_month;

-- 2. Monthly Cohort Retention Matrix
CREATE OR REPLACE TABLE analytics.mart_cohort_retention AS
WITH customer_orders AS (
    SELECT
        customer_unique_id,
        purchase_month,
        MIN(purchase_month) OVER (PARTITION BY customer_unique_id) AS cohort_month
    FROM analytics.fact_orders
    WHERE order_status = 'delivered'
      AND purchase_month >= '2017-01-01'
      AND purchase_month <= '2018-08-01'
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
    a.month_number,
    s.cohort_size,
    a.retained_customers,
    ROUND(a.retained_customers * 100.0 / s.cohort_size, 2) AS retention_rate_pct
FROM cohort_activity a
JOIN cohort_sizes s ON a.cohort_month = s.cohort_month
ORDER BY a.cohort_month, a.month_number;

-- 3. RFM (Recency, Frequency, Monetary) Customer Segmentation using NTILE()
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
        ROUND(SUM(f.total_payment_value), 2) AS monetary
    FROM analytics.fact_orders f
    WHERE f.order_status = 'delivered'
    GROUP BY f.customer_unique_id
),
rfm_scores AS (
    SELECT
        *,
        NTILE(5) OVER (ORDER BY recency_days DESC) AS r_score,
        NTILE(5) OVER (ORDER BY frequency ASC) AS f_score,
        NTILE(5) OVER (ORDER BY monetary ASC) AS m_score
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

-- 4. Delivery Delay vs. Review Score & Revenue Impact
CREATE OR REPLACE TABLE analytics.mart_delivery_impact AS
SELECT
    CASE
        WHEN delivery_delay_days IS NULL THEN 'Unknown'
        WHEN delivery_delay_days <= -3 THEN '1. Early (>3 days)'
        WHEN delivery_delay_days <= 0 THEN '2. On-Time'
        WHEN delivery_delay_days <= 3 THEN '3. Late (1-3 days)'
        WHEN delivery_delay_days <= 7 THEN '4. Late (4-7 days)'
        ELSE '5. Severely Late (>7 days)'
    END AS delivery_bucket,
    COUNT(DISTINCT order_id) AS total_orders,
    ROUND(SUM(total_payment_value), 2) AS total_revenue,
    ROUND(AVG(avg_review_score), 2) AS avg_review_score,
    ROUND(SUM(CASE WHEN avg_review_score <= 2 THEN 1 ELSE 0 END) * 100.0 / COUNT(*), 2) AS low_rating_pct
FROM analytics.fact_orders
WHERE order_status = 'delivered'
  AND delivery_delay_days IS NOT NULL
GROUP BY delivery_bucket
ORDER BY delivery_bucket;