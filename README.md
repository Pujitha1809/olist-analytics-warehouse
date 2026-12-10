# Olist E-Commerce Analytics Warehouse & Revenue Simulator

[![Streamlit App](https://static.streamlit.io/badges/streamlit_badge_black_white.svg)](https://olist-analytics-warehouse-3elehuuhspqskxsm4dj4hj.streamlit.app/)

**Live Demo:** [https://olist-analytics-warehouse-3elehuuhspqskxsm4dj4hj.streamlit.app/](https://olist-analytics-warehouse-3elehuuhspqskxsm4dj4hj.streamlit.app/)

An end-to-end **analytics engineering and business intelligence platform** built on the Brazilian Olist E-Commerce public dataset (~100K orders across 9 relational CSVs). The project ingests raw data into **DuckDB**, models a **7-table Kimball Star Schema** with fan-out protection, builds **6 SQL analytics marts** using window functions and CTEs, validates integrity with **automated data quality & unit tests**, and serves an interactive **Streamlit + Plotly executive dashboard** with a **What-If Revenue Simulator**.

---

## Architecture & Data Flow

```mermaid
flowchart LR
    A["9 Raw Olist CSVs<br/>(data/raw/)"] --> B["Python ETL<br/>(src/build_warehouse.py)"]
    B --> C["DuckDB raw.* Schema<br/>(9 Tables)"]
    C --> D["Star Schema SQL<br/>(sql/01_star_schema.sql)"]
    D --> E["DuckDB analytics.* Star Schema<br/>(5 Dimensions, 2 Facts)"]
    E --> F["8 Automated DQ Checks"]
    E --> G["Analytics Marts SQL<br/>(sql/02_analytics_marts.sql)"]
    G --> H["6 Pre-Aggregated Marts<br/>(analytics.mart_*)"]
    H --> I["CLI Summary<br/>(src/run_analytics.py)"]
    H --> J["Streamlit Dashboard &<br/>What-If Simulator<br/>(app/dashboard.py)"]
```

---

## Key Engineering & Modeling Highlights

- **Fan-Out Prevention at Order Grain:** In Olist, an order can have multiple items, split payments (`order_payments`), and multiple reviews (`order_reviews`). `analytics.fact_orders` pre-aggregates items, payments, and reviews inside CTEs before joining, guaranteeing a strict **1-row-per-order** grain (`99,441` rows = `99,441` distinct `order_id`s).
- **Consistent Calendar-Date SLA Logic:** `order_estimated_delivery_date` in the raw data is stored at midnight (`00:00:00`). Comparing `CAST(delivered_ts AS DATE) > CAST(estimated_delivery_ts AS DATE)` keeps `is_late_delivery` 100% consistent with `delivery_delay_days` across `fact_orders` and `mart_delivery_impact`.
- **Geolocation Deduplication:** Condenses `1,000,163` noisy coordinate rows into `19,011` clean zip-code prefix centroids in `analytics.dim_geolocation` using `MEDIAN(lat/lng)` and `MODE(city/state)` bounded to Brazil coordinates.
- **Complete English Category Coverage:** `analytics.dim_products` resolves `category_translation` and maps unmapped Portuguese categories (`pc_gamer`, `portateis_cozinha_e_preparadores_de_alimentos` -> `small_kitchen_appliances`).
- **Deterministic RFM Scoring:** Because ~97% of Olist customers have `frequency = 1`, `mart_rfm_segments` pairs deterministic `NTILE(5)` with `customer_unique_id` tie-breaking for Recency/Monetary and rule-based tiers for Frequency (`1`, `3`, `5`).
- **Annualized What-If Financial Modeling:** The simulator benchmarks levers against the **Trailing 12-Month (Sep 2017 – Aug 2018)** run-rate rather than mixing multi-year totals with annual projections.

---

## Star Schema & Analytics Marts

### Star Schema (`analytics.*`)

| Table | Type | Grain | Rows | Description |
| :--- | :--- | :--- | ---: | :--- |
| `dim_customers` | Dimension | `customer_id` | 99,441 | Customer geography + `customer_unique_id` for true person-level tracking |
| `dim_sellers` | Dimension | `seller_id` | 3,095 | Seller zip prefix, normalized city, and state |
| `dim_products` | Dimension | `product_id` | 32,951 | English categories, dimensions, weight, and computed volume (`cm³`) |
| `dim_geolocation` | Dimension | `zip_code` | 19,011 | Median lat/lng and canonical city/state per zip prefix |
| `dim_date` | Dimension | `date_key` | 1,096 | Daily calendar table (`2016-01-01` to `2018-12-31`) |
| `fact_order_items` | Fact | `(order_id, order_item_id)` | 112,650 | Item price, freight value, seller, product, and shipping SLA |
| `fact_orders` | Fact | `order_id` | 99,441 | Order lifecycle timestamps, delivery SLA metrics, payments, and reviews |

### Analytics Marts (`analytics.mart_*`)

1. **`mart_monthly_kpis`**: Monthly delivered orders, active customers, GMV, freight, revenue, AOV, late delivery rate, average review score, and MoM growth (`LAG()`).
2. **`mart_cohort_retention`**: Monthly customer acquisition cohorts and repeat-purchase retention across Months 0–12.
3. **`mart_rfm_segments`**: Customer-level Recency, Frequency, Monetary scores across `93,358` unique delivered customers (`Champions`, `At-Risk VIPs`, `Loyal / Potential`, `Regular`, `Hibernating`).
4. **`mart_delivery_impact`**: Order volume, revenue, average delivery days, average review score, and low-rating share (1–2 stars) across 5 SLA buckets.
5. **`mart_category_performance`**: Category revenue rank, share, GMV, freight-to-price ratio, late delivery %, and average rating.
6. **`mart_state_logistics`**: State-level order volume, revenue, freight, median/mean delivery days, late %, review score, and map coordinates.

---

## Key Business Findings (Jan 2017 – Aug 2018 Delivered Orders)

- **Executive Scale:** `96,211` delivered orders generating **R$ 15.38M** in revenue (**R$ 159.81** AOV), **6.79%** late delivery rate, and **4.16 / 5.0** average review score.
- **Delivery Delays Drive 1–2 Star Reviews:**
  - **Early (>3 days):** `85,632` orders (`88.77%`), **4.30** avg rating, **9.11%** low-rating share.
  - **On-Time:** `4,304` orders (`4.46%`), **4.11** avg rating, **11.62%** low-rating share.
  - **Late (1–3 days):** `1,870` orders (`1.94%`), **3.29** avg rating, **32.18%** low-rating share.
  - **Late (4–7 days):** `1,802` orders (`1.87%`), **2.11** avg rating, **67.56%** low-rating share.
  - **Severely Late (>7 days):** `2,862` orders (`2.97%`), **1.70** avg rating, **79.18%** low-rating share.
- **At-Risk VIP Opportunity:** `14,539` **At-Risk VIPs** represent **R$ 4.51M** in historical revenue (**R$ 310.33** avg LTV, highest of all segments) with an average recency of `392.6` days.
- **One-Time Acquisition Skew:** Month-1 cohort retention hovers between **0.18% and 0.72%**, highlighting post-delivery CRM as a major untapped retention lever.
- **Regional Logistics Divide:** **SP** averages **8.7 delivery days** (`4.49%` late, `4.25` rating), whereas **RJ** averages **15.2 days** (`12.11%` late, `3.97` rating) and **BA** averages **19.3 days** (`12.16%` late, `3.93` rating).
- **Top Categories:** `health_beauty` (**R$ 1.41M**, `9.16%` share), `watches_gifts` (**R$ 1.26M**, `8.20%`), and `bed_bath_table` (**R$ 1.23M**, `7.95%`).

---

## Project Structure

```text
olist-analytics-warehouse/
├── app/
│   └── dashboard.py              # 5-tab Streamlit + Plotly dashboard & What-If Simulator
├── data/
│   ├── marts/                    # 6 lightweight ZSTD Parquet marts (~1.96 MB) for Cloud deploy
│   ├── raw/                      # 9 Olist source CSV datasets (gitignored)
│   └── olist_warehouse.duckdb    # Persisted DuckDB analytical warehouse (gitignored)
├── sql/
│   ├── 01_star_schema.sql        # DDL for dimensions & fan-out-safe fact tables
│   └── 02_analytics_marts.sql    # 6 analytical marts (KPIs, Cohorts, RFM, SLA, Categories, States)
├── src/
│   ├── build_warehouse.py        # Raw ingestion, Star Schema build & 8 automated DQ checks
│   └── run_analytics.py          # Mart execution, Parquet export & CLI summary printer
├── tests/
│   └── test_warehouse.py         # Unittest suite verifying grain, FK integrity & mart invariants
├── .gitignore
├── README.md
└── requirements.txt
```

---

## Quickstart

### 1. Set Up Environment

```bash
python -m venv venv
# Windows (PowerShell)
.\venv\Scripts\Activate.ps1
# macOS / Linux
# source venv/bin/activate

pip install -r requirements.txt
```

### 2. Build the DuckDB Warehouse & Run Data Quality Checks

```bash
python src/build_warehouse.py
```

Runs raw CSV ingestion (`9` tables), builds the `analytics` Star Schema (`7` tables), and executes `8` automated data quality checks (exiting non-zero if any check fails).

### 3. Build Analytics Marts & Print CLI Summaries

```bash
python src/run_analytics.py
```

### 4. Run Automated Warehouse Tests

```bash
python -m unittest discover -s tests -v
```

### 5. Launch the Interactive Streamlit Dashboard

```bash
python -m streamlit run app/dashboard.py
```

The dashboard automatically reads from `data/olist_warehouse.duckdb` when built locally and falls back seamlessly to the lightweight Parquet marts in `data/marts/` for Streamlit Community Cloud deployment.

---

## Tech Stack

- **Storage & OLAP Engine:** DuckDB
- **Transformations & Modeling:** SQL (CTEs, Window Functions, `NTILE`, `LAG`, `MEDIAN`, `MODE`)
- **Orchestration & Testing:** Python (`pathlib`, `argparse`, `unittest`)
- **Visualization & Simulation:** Streamlit, Plotly, Pandas, PyArrow
