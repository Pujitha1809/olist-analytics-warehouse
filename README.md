# Olist E-Commerce Analytics Warehouse & Revenue Simulator

[![CI](https://github.com/Pujitha1809/olist-analytics-warehouse/actions/workflows/ci.yml/badge.svg)](https://github.com/Pujitha1809/olist-analytics-warehouse/actions/workflows/ci.yml)
[![Streamlit App](https://static.streamlit.io/badges/streamlit_badge_black_white.svg)](https://olist-analytics-warehouse-3elehuuhspqskxsm4dj4hj.streamlit.app/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**Live Demo:** [https://olist-analytics-warehouse-3elehuuhspqskxsm4dj4hj.streamlit.app/](https://olist-analytics-warehouse-3elehuuhspqskxsm4dj4hj.streamlit.app/)

An end-to-end **analytics engineering and business intelligence platform** built on the Brazilian Olist E-Commerce public dataset (~100K orders across 9 relational CSVs). The project ingests raw data into **DuckDB**, models a **7-table Kimball Star Schema** with fan-out protection, builds **7 SQL analytics marts** using window functions and CTEs, validates integrity with **11 warehouse checks + 1 mart reconciliation** plus synthetic/Parquet unit tests, and serves an interactive **Streamlit + Plotly dashboard** with an anchored **What-If Revenue Simulator**.

---

## Architecture & Data Flow

```mermaid
flowchart LR
    A["9 Raw Olist CSVs<br/>(data/raw/)"] --> B["Python ETL<br/>(src/build_warehouse.py)"]
    B --> C["DuckDB raw.* Schema<br/>(9 Tables)"]
    C --> D["Star Schema SQL<br/>(sql/01_star_schema.sql)"]
    D --> E["DuckDB analytics.* Star Schema<br/>(5 Dimensions incl. dim_date, 2 Facts)"]
    E --> F["11 Warehouse Checks<br/>(src/build_warehouse.py)"]
    E --> G["Analytics Marts SQL<br/>(sql/02_analytics_marts.sql)"]
    G --> H["7 Pre-Aggregated Marts<br/>(analytics.mart_*)"]
    H --> I["1 Mart Reconciliation +<br/>Parquet / --export-csv<br/>(src/run_analytics.py)"]
    H --> J["Streamlit Dashboard &<br/>What-If Simulator<br/>(app/dashboard.py)"]
```

---

## Key Design Decisions

- **Pre-Aggregation Before Joining (Fan-Out Prevention):** In Olist, a single order can span multiple items (`order_items`), split payment rows (`order_payments`), and multiple review records (`order_reviews`). `analytics.fact_orders` aggregates each child table inside dedicated CTEs before joining to `raw.orders`, preserving a strict **1-row-per-order** grain (`99,441` rows = `99,441` distinct `order_id`s) and exact revenue reconciliation.
- **Deterministic `NTILE(5)` + Rule-Based Frequency in RFM:** Roughly `97%` of delivered Olist customers placed only 1 order (`2,801 / 93,358 = 3.00%` repeat-customer rate). Using `NTILE(5)` on `frequency` would split identical 1-order customers arbitrarily. Instead, `mart_rfm_segments` applies deterministic `NTILE(5)` with `customer_unique_id` tie-breaking for Recency (`r_score`) and Monetary (`m_score`), paired with rule-based Frequency tiers (`1` for 1 order, `3` for 2 orders, `5` for 3+ orders).
- **Calendar-Date SLA Comparison:** Raw `order_estimated_delivery_date` values are stored at midnight (`00:00:00`), whereas `order_delivered_customer_date` includes delivery time of day. Comparing `CAST(delivered_ts AS DATE) > CAST(estimated_delivery_ts AS DATE)` aligns `is_late_delivery` with `delivery_delay_days > 0` and avoids misclassifying same-day deliveries as late.
- **Cross-Year Cohort Attribution:** `mart_cohort_retention` computes each customer's first purchase month over *all* delivered orders before filtering cohorts to `2017-01`–`2018-08`, preventing 2016 buyers who reordered in 2017 from inflating early-2017 acquisition counts.
- **Dual-Mode Storage (DuckDB Locally, ZSTD Parquet on Cloud):** `app/dashboard.py` reads `data/olist_warehouse.duckdb` when present locally and automatically falls back to lightweight ZSTD-compressed `data/marts/*.parquet` (`1.96 MB` total) for Streamlit Community Cloud deployment.

---

## Star Schema & Analytics Marts

### Star Schema (`analytics.*`)

| Table | Type | Grain | Rows | Description |
| :--- | :--- | :--- | ---: | :--- |
| `dim_customers` | Dimension | `customer_id` | 99,441 | Customer geography + `customer_unique_id` for person-level tracking |
| `dim_sellers` | Dimension | `seller_id` | 3,095 | Seller zip prefix, normalized city, and state |
| `dim_products` | Dimension | `product_id` | 32,951 | English categories (including unmapped fallbacks), dimensions, and `product_volume_cm3` |
| `dim_geolocation` | Dimension | `zip_code` | 19,011 | Median lat/lng and canonical city/state per zip prefix (Brazil-bounded) |
| `dim_date` | Dimension | `date_key` | 1,096 | Daily calendar dimension (`2016-01-01` to `2018-12-31`) with weekend flags |
| `fact_order_items` | Fact | `(order_id, order_item_id)` | 112,650 | Item price, freight, seller, product, `purchase_date_key` (FK to `dim_date`), and shipping SLA |
| `fact_orders` | Fact | `order_id` | 99,441 | Lifecycle timestamps, `purchase_date_key` (FK to `dim_date`), delivery SLA metrics, payments, and reviews |

### Analytics Marts (`analytics.mart_*`)

1. **`mart_monthly_kpis`**: Monthly delivered orders, active customers, weekend/weekday split (`dim_date`), GMV, freight, revenue, AOV, late delivery rate, avg review score, and MoM growth (`LAG()`).
2. **`mart_cohort_retention`**: Observable monthly customer acquisition cohort grid (`cohort_month` × `month_number` `0..12` up to `2018-08`), computing true first-order attribution across all years, `0.00%` for zero-retention observable cells, and omitting unobservable future cells.
3. **`mart_rfm_segments`**: Customer-level Recency, Frequency, and Monetary scores across `93,358` unique delivered customers (`Champions`, `At-Risk VIPs`, `Loyal / Potential`, `Regular`, `Hibernating`).
   - **At-Risk VIPs Definition:** Customers in the top-two Monetary quintiles (`m_score >= 4`) **and** bottom-two Recency quintiles (`r_score <= 2`) — in this dataset, mostly high-spend single-purchase buyers inactive for 12+ months.
4. **`mart_delivery_impact`**: Order volume, order share, revenue, average delivery days, average review score, and low-rating share (1–2 stars) across 5 SLA buckets.
5. **`mart_delivery_impact_by_state`**: Same delivery SLA breakdown segmented by `customer_state` (`fact_orders` order grain) to test for state-level confounding.
6. **`mart_category_performance`**: Category revenue rank, share, GMV, freight-to-price ratio, late delivery %, and average rating.
7. **`mart_state_logistics`**: State-level order volume, revenue, freight, median/mean delivery days, late %, review score, and map coordinates.

---

## Key Business Findings (Jan 2017 – Aug 2018 Delivered Orders)

- **Executive Scale & Cadence:** `96,211` delivered orders generating **R$ 15.38M** (`R$ 15,375,875.44`) in revenue (**R$ 159.81** AOV), **6.79%** late delivery rate, **4.16 / 5.0** avg review score, and **23.01%** (`22,134` orders) placed on weekends.
- **Delivery Delays Are Associated with Lower Review Scores:**
  - **Early (>3 days):** `85,632` orders (`88.77%`), **4.30** avg rating, **9.11%** low-rating share (1–2 stars).
  - **On-Time:** `4,304` orders (`4.46%`), **4.11** avg rating, **11.62%** low-rating share.
  - **Late (1–3 days):** `1,870` orders (`1.94%`), **3.29** avg rating, **32.18%** low-rating share.
  - **Late (4–7 days):** `1,802` orders (`1.87%`), **2.11** avg rating, **67.56%** low-rating share.
  - **Severely Late (>7 days):** `2,862` orders (`2.97%`), **1.70** avg rating, **79.18%** low-rating share.
  - *Note on Early vs. On-Time:* On-Time orders (`4.11`) rate lower than Early orders (`4.30`); this is an empirical observation in the data, not an explanation of customer expectations or causes.
- **State Confounder Check (`mart_delivery_impact_by_state`):** Within each of the top 5 states by order volume (`SP`, `RJ`, `MG`, `RS`, `PR`), average review scores still decline monotonically from Early (`4.25–4.33`) through On-Time (`4.01–4.20`) to Severely Late >7 days (`1.53–2.01`), showing that the delay-to-lower-rating association persists after controlling for state mix.
- **At-Risk VIP Segment:** `14,539` **At-Risk VIPs** represent **R$ 4.51M** in historical revenue (**R$ 310.33** avg LTV, highest of all segments) with an average recency of `392.6` days.
- **One-Time Acquisition Skew:** Only **3.00%** (`2,801` of `93,358`) of delivered customers placed 2+ orders. Month-1 cohort retention spans **0.18% to 0.72%** across 2017–2018 cohorts (with `2017-01` cohort size at `717` after excluding 2016 repeat buyers, and `2017-01` Month-9 explicitly recorded at `0.00%`). Early cohorts are small enough that a single returning buyer shifts a cell by 0.1–0.3 percentage points.
- **Regional Logistics Divide:** **SP** averages **8.7 delivery days** (`4.49%` late, `4.25` rating), whereas **RJ** averages **15.2 days** (`12.11%` late, `3.97` rating) and **BA** averages **19.3 days** (`12.16%` late, `3.93` rating).
- **Top Categories:** `health_beauty` (**R$ 1.41M**, `9.16%` share), `watches_gifts` (**R$ 1.26M**, `8.20%`), and `bed_bath_table` (**R$ 1.23M**, `7.95%`).

---

## Dashboard Previews

<!-- TODO: Add dashboard screenshots to docs/images/ (executive_overview.png, delivery_impact.png, revenue_simulator.png) -->

- **Executive Overview:** `docs/images/executive_overview.png` *(placeholder)*
- **Delivery Impact & State Confounder Check:** `docs/images/delivery_impact.png` *(placeholder)*
- **What-If Revenue Simulator:** `docs/images/revenue_simulator.png` *(placeholder)*

---

## Limitations & Assumptions

- **Historical Sample Scope:** The Olist public dataset covers a `2016–2018` sample of Brazilian marketplace orders (`2017-01`–`2018-08` for complete operational months) and may not reflect post-2018 marketplace dynamics.
- **Revenue vs. GMV Definition:** Mart `total_revenue` equals `total_payment_value` (which includes customer-paid freight), whereas `total_gmv` tracks item price alone.
- **Calendar-Date SLA:** `is_late_delivery` compares calendar dates (`delivered_ts::DATE > estimated_delivery_ts::DATE`) because estimated delivery timestamps carry a `00:00:00` time component.
- **Low Repeat-Purchase Base:** Because `97%` of customers are single-order buyers, simulator win-back and repeat-conversion defaults are anchored to the observed `3.00%` repeat rate; simulator outputs are **illustrative scenario estimates, not predictive forecasts**.
- **Observational Analysis:** All delivery-delay, review-score, and regional findings represent empirical associations, not causal proof.

## Recommendations (Hypotheses to Test)

- **Prioritize Carrier & Hub Interventions in High-Delay States:** Test carrier diversification or regional fulfillment incentives in `RJ` (`12.11%` late) and `BA` (`12.16%` late) to measure whether reducing >3-day delays correlates with improved review scores.
- **Proactive Early-Warning Alerts:** Pilot automated customer notifications and SLA buffer adjustments when carrier handover lags suggest an order is at risk of crossing into the 4–7 day or >7 day late buckets (`67.56%`–`79.18%` low-rating share).
- **Post-Delivery CRM Experiments on High-LTV Cohorts:** Run controlled A/B win-back campaigns targeting `At-Risk VIPs` (`14,539` customers) and first-time buyers in high-repeat categories (`health_beauty`, `bed_bath_table`) to test whether Month-1 retention can lift above the `0.18%–0.72%` baseline.

---

## Project Structure

```text
olist-analytics-warehouse/
├── .github/workflows/ci.yml      # GitHub Actions CI running synthetic + Parquet tests
├── app/
│   └── dashboard.py              # 5-tab Streamlit + Plotly dashboard & What-If Simulator
├── data/
│   ├── marts/                    # 7 lightweight ZSTD Parquet marts (~1.96 MB) for Cloud deploy
│   ├── raw/                      # 9 Olist source CSV datasets (gitignored)
│   └── olist_warehouse.duckdb    # Persisted DuckDB analytical warehouse (gitignored)
├── docs/images/                  # Placeholder folder for dashboard screenshots
├── sql/
│   ├── 01_star_schema.sql        # DDL for dimensions & fan-out-safe fact tables
│   └── 02_analytics_marts.sql    # 7 analytical marts (KPIs, Cohorts, RFM, SLA, Confounder, Categories, States)
├── src/
│   ├── build_warehouse.py        # Raw ingestion, Star Schema build & 11 warehouse checks
│   └── run_analytics.py          # 7 marts, 1 mart reconciliation, Parquet/CSV export & CLI summaries
├── tests/
│   └── test_warehouse.py         # Synthetic pipeline, local DuckDB, and Parquet mart test suites
├── .gitignore
├── LICENSE
├── README.md
└── requirements.txt
```

---

## Quickstart

### 1. Get the Data

Download the **Brazilian E-Commerce Public Dataset by Olist** (`olistbr/brazilian-ecommerce`) from [Kaggle](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) and extract all 9 CSVs into `data/raw/`:

- `olist_customers_dataset.csv`
- `olist_geolocation_dataset.csv`
- `olist_order_items_dataset.csv`
- `olist_order_payments_dataset.csv`
- `olist_order_reviews_dataset.csv`
- `olist_orders_dataset.csv`
- `olist_products_dataset.csv`
- `olist_sellers_dataset.csv`
- `product_category_name_translation.csv`

*(Note: You can still launch the Streamlit dashboard and run the synthetic + Parquet test suite without downloading the raw CSVs, using the committed `data/marts/*.parquet` snapshots.)*

### 2. Set Up Environment

```bash
python -m venv venv
# Windows (PowerShell)
.\venv\Scripts\Activate.ps1
# macOS / Linux
# source venv/bin/activate

pip install -r requirements.txt
```

### 3. Build the DuckDB Warehouse & Run Data Quality Checks

```bash
python src/build_warehouse.py
```

Ingests all `9` raw CSVs, builds the `analytics` Star Schema (`7` tables), and runs `11` warehouse checks (exiting non-zero on failure).

### 4. Build Analytics Marts & Export Parquet Snapshots

```bash
python src/run_analytics.py
```

Builds all `7` analytics marts, runs `1` mart reconciliation check against `fact_orders` (**11 warehouse checks + 1 mart reconciliation** total), prints CLI summaries, and exports ZSTD Parquet snapshots to `data/marts/`.

### 5. Use the Marts in Power BI or Tableau

To export all 7 analytics marts as headered CSV files into `data/marts_csv/` for direct import into Power BI, Tableau, or Excel:

```bash
python src/run_analytics.py --export-csv
```

### 6. Run Automated Warehouse Tests

```bash
python -m unittest discover -s tests -v
```

### 7. Launch the Interactive Streamlit Dashboard

```bash
python -m streamlit run app/dashboard.py
```

The dashboard automatically reads from `data/olist_warehouse.duckdb` when built locally and falls back seamlessly to the lightweight Parquet marts in `data/marts/` for Streamlit Community Cloud deployment.

---

## Tech Stack

- **Storage & OLAP Engine:** DuckDB
- **Transformations & Modeling:** SQL (CTEs, Window Functions, `NTILE`, `LAG`, `MEDIAN`, `MODE`)
- **Orchestration, Testing & CI:** Python (`pathlib`, `argparse`, `unittest`), GitHub Actions
- **Visualization & Simulation:** Streamlit, Plotly, Pandas, PyArrow
