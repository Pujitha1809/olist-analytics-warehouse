"""Automated tests for synthetic ETL/mart pipelines, local DuckDB warehouse, and Parquet marts."""

from __future__ import annotations

import csv
import io
from contextlib import redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest
import duckdb
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "src"))

from build_warehouse import SQL_PATH as STAR_SQL_PATH, run_pipeline  # noqa: E402
from run_analytics import ANALYTICS_MARTS, SQL_PATH as MARTS_SQL_PATH, build_marts  # noqa: E402

DB_PATH = ROOT_DIR / "data" / "olist_warehouse.duckdb"
MARTS_DIR = ROOT_DIR / "data" / "marts"


def _write_csv(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    """Write a small synthetic CSV file for pipeline testing."""
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)


def _create_synthetic_raw_dataset(raw_dir: Path) -> None:
    """Create minimal synthetic Olist CSVs covering fan-out, SLA, null, and cohort edge cases."""
    _write_csv(
        raw_dir / "olist_customers_dataset.csv",
        ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"],
        [
            ["c1", "u1", "01001", "sao paulo", "sp"],
            ["c2", "u2", "20010", "rio de janeiro", "rj"],
            ["c3", "u3", "30110", "belo horizonte", "mg"],
            ["c4", "u4", "01001", "sao paulo", "sp"],
            ["c5", "u5", "01001", "sao paulo", "sp"],
            ["c6", "u6", "20010", "rio de janeiro", "rj"],
            ["c7_a", "u_2016", "01001", "sao paulo", "sp"],
            ["c7_b", "u_2016", "01001", "sao paulo", "sp"],
        ],
    )
    _write_csv(
        raw_dir / "olist_sellers_dataset.csv",
        ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"],
        [["s1", "01001", "sao paulo", "sp"]],
    )
    _write_csv(
        raw_dir / "olist_geolocation_dataset.csv",
        ["geolocation_zip_code_prefix", "geolocation_lat", "geolocation_lng", "geolocation_city", "geolocation_state"],
        [
            ["01001", -23.55, -46.63, "sao paulo", "SP"],
            ["20010", -22.90, -43.17, "rio de janeiro", "RJ"],
            ["30110", -19.92, -43.94, "belo horizonte", "MG"],
        ],
    )
    _write_csv(
        raw_dir / "olist_products_dataset.csv",
        [
            "product_id",
            "product_category_name",
            "product_name_lenght",
            "product_description_lenght",
            "product_photos_qty",
            "product_weight_g",
            "product_length_cm",
            "product_height_cm",
            "product_width_cm",
        ],
        [
            ["p1", "beleza_saude", 10, 50, 2, 200, 10, 5, 5],
            ["p2", "pc_gamer", 12, 60, 1, 500, 20, 10, 10],
        ],
    )
    _write_csv(
        raw_dir / "product_category_name_translation.csv",
        ["product_category_name", "product_category_name_english"],
        [["beleza_saude", "health_beauty"]],
    )
    _write_csv(
        raw_dir / "olist_orders_dataset.csv",
        [
            "order_id",
            "customer_id",
            "order_status",
            "order_purchase_timestamp",
            "order_approved_at",
            "order_delivered_carrier_date",
            "order_delivered_customer_date",
            "order_estimated_delivery_date",
        ],
        [
            # Multi-item early order
            ["o1", "c1", "delivered", "2017-02-10 10:00:00", "2017-02-10 11:00:00", "2017-02-11 10:00:00", "2017-02-15 12:00:00", "2017-02-25 00:00:00"],
            # Split payment early order
            ["o2", "c2", "delivered", "2017-02-12 09:00:00", "2017-02-12 09:30:00", "2017-02-13 10:00:00", "2017-02-18 10:00:00", "2017-02-28 00:00:00"],
            # Multiple reviews, delivered same calendar day as estimated (14:00 vs 00:00 -> on time)
            ["o3", "c3", "delivered", "2017-03-04 15:00:00", "2017-03-04 15:30:00", "2017-03-05 10:00:00", "2017-03-10 14:00:00", "2017-03-10 00:00:00"],
            # Late order (+5 days)
            ["o4", "c4", "delivered", "2017-03-05 11:00:00", "2017-03-05 11:20:00", "2017-03-06 10:00:00", "2017-03-20 16:00:00", "2017-03-15 00:00:00"],
            # Undelivered (canceled) order
            ["o5", "c5", "canceled", "2017-04-01 12:00:00", "2017-04-01 12:10:00", None, None, "2017-04-20 00:00:00"],
            # Delivered with NULL delivery date
            ["o6", "c6", "delivered", "2017-04-02 12:00:00", "2017-04-02 12:15:00", "2017-04-03 10:00:00", None, "2017-04-20 00:00:00"],
            # 2016 customer first order + 2017-01 repeat order (must NOT enter 2017-01 cohort)
            ["o7", "c7_a", "delivered", "2016-11-15 10:00:00", "2016-11-15 10:15:00", "2016-11-16 10:00:00", "2016-11-20 10:00:00", "2016-11-30 00:00:00"],
            ["o8", "c7_b", "delivered", "2017-01-20 10:00:00", "2017-01-20 10:15:00", "2017-01-21 10:00:00", "2017-01-25 10:00:00", "2017-02-05 00:00:00"],
        ],
    )
    _write_csv(
        raw_dir / "olist_order_items_dataset.csv",
        ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"],
        [
            ["o1", 1, "p1", "s1", "2017-02-14 00:00:00", 100.0, 15.0],
            ["o1", 2, "p2", "s1", "2017-02-14 00:00:00", 50.0, 10.0],
            ["o2", 1, "p1", "s1", "2017-02-16 00:00:00", 80.0, 20.0],
            ["o3", 1, "p1", "s1", "2017-03-08 00:00:00", 120.0, 15.0],
            ["o4", 1, "p2", "s1", "2017-03-09 00:00:00", 200.0, 25.0],
            ["o5", 1, "p1", "s1", "2017-04-05 00:00:00", 60.0, 10.0],
            ["o6", 1, "p1", "s1", "2017-04-06 00:00:00", 90.0, 12.0],
            ["o7", 1, "p1", "s1", "2016-11-18 00:00:00", 70.0, 10.0],
            ["o8", 1, "p2", "s1", "2017-01-24 00:00:00", 110.0, 15.0],
        ],
    )
    _write_csv(
        raw_dir / "olist_order_payments_dataset.csv",
        ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"],
        [
            ["o1", 1, "credit_card", 2, 175.0],
            ["o2", 1, "credit_card", 1, 60.0],
            ["o2", 2, "voucher", 1, 40.0],
            ["o3", 1, "boleto", 1, 135.0],
            ["o4", 1, "credit_card", 3, 225.0],
            ["o5", 1, "credit_card", 1, 70.0],
            ["o6", 1, "debit_card", 1, 102.0],
            ["o7", 1, "credit_card", 1, 80.0],
            ["o8", 1, "credit_card", 2, 125.0],
        ],
    )
    _write_csv(
        raw_dir / "olist_order_reviews_dataset.csv",
        ["review_id", "order_id", "review_score", "review_comment_title", "review_comment_message", "review_creation_date", "review_answer_timestamp"],
        [
            ["r1", "o1", 5, "", "", "2017-02-16 00:00:00", "2017-02-17 00:00:00"],
            ["r2", "o2", 5, "", "", "2017-02-19 00:00:00", "2017-02-20 00:00:00"],
            ["r3a", "o3", 4, "", "", "2017-03-11 00:00:00", "2017-03-12 00:00:00"],
            ["r3b", "o3", 2, "", "", "2017-03-11 00:00:00", "2017-03-12 00:00:00"],
            ["r4", "o4", 1, "", "", "2017-03-21 00:00:00", "2017-03-22 00:00:00"],
            ["r5", "o5", 2, "", "", "2017-04-10 00:00:00", "2017-04-11 00:00:00"],
            ["r6", "o6", 4, "", "", "2017-04-15 00:00:00", "2017-04-16 00:00:00"],
            ["r7", "o7", 5, "", "", "2016-11-21 00:00:00", "2016-11-22 00:00:00"],
            ["r8", "o8", 5, "", "", "2017-01-26 00:00:00", "2017-01-27 00:00:00"],
        ],
    )


def _assert_cohort_observable_grid(test_case: unittest.TestCase, cohort_df: pd.DataFrame) -> None:
    """Verify every cohort covers 0..min(12, months to 2018-08), month 0 is 100%, and no out-of-window rows exist."""
    test_case.assertGreater(len(cohort_df), 0)
    df = cohort_df.copy()
    df["cohort_dt"] = pd.to_datetime(df["cohort_month"])

    for cohort_dt, group in df.groupby("cohort_dt"):
        months_to_end = (2018 - cohort_dt.year) * 12 + (8 - cohort_dt.month)
        expected_months = list(range(0, min(12, months_to_end) + 1))
        actual_months = sorted(int(m) for m in group["month_number"].tolist())
        test_case.assertEqual(
            actual_months,
            expected_months,
            f"Cohort {cohort_dt.strftime('%Y-%m')} month_numbers {actual_months} != {expected_months}",
        )
        m0_rate = float(group.loc[group["month_number"] == 0, "retention_rate_pct"].iloc[0])
        test_case.assertEqual(m0_rate, 100.00)


class TestSyntheticWarehousePipeline(unittest.TestCase):
    """Run the full ETL and mart pipeline on a synthetic dataset with zero external files."""

    def test_synthetic_end_to_end_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            raw_dir = tmp_path / "raw"
            raw_dir.mkdir(parents=True)
            db_path = tmp_path / "test.duckdb"
            marts_dir = tmp_path / "marts"
            csv_dir = tmp_path / "marts_csv"
            _create_synthetic_raw_dataset(raw_dir)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc_build = run_pipeline(
                    db_path=db_path,
                    raw_dir=raw_dir,
                    sql_path=STAR_SQL_PATH,
                    strict=True,
                )
                rc_marts = build_marts(
                    db_path=db_path,
                    sql_path=MARTS_SQL_PATH,
                    marts_dir=marts_dir,
                    export_csv=True,
                    csv_dir=csv_dir,
                    strict=True,
                )

            self.assertEqual(rc_build, 0)
            self.assertEqual(rc_marts, 0)

            con = duckdb.connect(str(db_path), read_only=True)
            try:
                # 1 row per order in fact_orders (no fan-out from multi-item, split-payment, multi-review)
                self.assertEqual(con.execute("SELECT COUNT(*) FROM analytics.fact_orders").fetchone()[0], 8)
                self.assertEqual(con.execute("SELECT COUNT(DISTINCT order_id) FROM analytics.fact_orders").fetchone()[0], 8)

                # Item & payment totals reconcile to raw
                o1_row = con.execute(
                    "SELECT item_count, total_item_price, total_payment_value FROM analytics.fact_orders WHERE order_id='o1'"
                ).fetchone()
                self.assertEqual(o1_row, (2, 150.0, 175.0))
                o2_pay = con.execute(
                    "SELECT total_payment_value FROM analytics.fact_orders WHERE order_id='o2'"
                ).fetchone()[0]
                self.assertEqual(o2_pay, 100.0)
                o3_rev = con.execute(
                    "SELECT avg_review_score, review_count, is_late_delivery FROM analytics.fact_orders WHERE order_id='o3'"
                ).fetchone()
                self.assertEqual(o3_rev, (3.0, 2, 0))

                # Late order & null delivery date flags
                self.assertEqual(
                    con.execute("SELECT is_late_delivery, delivery_delay_days FROM analytics.fact_orders WHERE order_id='o4'").fetchone(),
                    (1, 5),
                )
                self.assertIsNone(
                    con.execute("SELECT is_late_delivery FROM analytics.fact_orders WHERE order_id='o6'").fetchone()[0]
                )

                # RFM bounds 1..5
                bad_rfm = con.execute(
                    """
                    SELECT COUNT(*) FROM analytics.mart_rfm_segments
                    WHERE r_score NOT BETWEEN 1 AND 5
                       OR f_score NOT BETWEEN 1 AND 5
                       OR m_score NOT BETWEEN 1 AND 5
                    """
                ).fetchone()[0]
                self.assertEqual(bad_rfm, 0)

                # Cohort Month 0 = 100%, observable grid complete, and 2016 customer u_2016 excluded from 2017-01
                cohort_df = con.execute("SELECT * FROM analytics.mart_cohort_retention").df()
                _assert_cohort_observable_grid(self, cohort_df)
                jan_2017_cohort = con.execute(
                    "SELECT COUNT(*) FROM analytics.mart_cohort_retention WHERE cohort_label = '2017-01'"
                ).fetchone()[0]
                self.assertEqual(jan_2017_cohort, 0)

                # Confounder check mart populated
                state_rows = con.execute("SELECT COUNT(*) FROM analytics.mart_delivery_impact_by_state").fetchone()[0]
                self.assertGreater(state_rows, 0)
            finally:
                con.close()

            for mart_name in ANALYTICS_MARTS:
                self.assertTrue((marts_dir / f"{mart_name}.parquet").is_file())
                self.assertTrue((csv_dir / f"{mart_name}.csv").is_file())


@unittest.skipUnless(DB_PATH.is_file(), "Local DuckDB warehouse not present; skipping local DB integration tests.")
class TestOlistWarehouseIntegration(unittest.TestCase):
    """Verify Star Schema grain, referential integrity, and mart invariants on the full DuckDB warehouse."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.con = duckdb.connect(str(DB_PATH), read_only=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.con.close()

    def test_expected_tables_exist_and_non_empty(self) -> None:
        expected_tables = [
            "dim_customers",
            "dim_sellers",
            "dim_products",
            "dim_geolocation",
            "dim_date",
            "fact_order_items",
            "fact_orders",
            *ANALYTICS_MARTS,
        ]
        for tbl in expected_tables:
            count = self.con.execute(f"SELECT COUNT(*) FROM analytics.{tbl}").fetchone()[0]
            self.assertGreater(count, 0, f"analytics.{tbl} should not be empty")

    def test_no_fan_out_in_fact_orders(self) -> None:
        raw_orders = self.con.execute("SELECT COUNT(*) FROM raw.orders").fetchone()[0]
        fact_orders = self.con.execute("SELECT COUNT(*) FROM analytics.fact_orders").fetchone()[0]
        distinct_orders = self.con.execute("SELECT COUNT(DISTINCT order_id) FROM analytics.fact_orders").fetchone()[0]
        self.assertEqual(raw_orders, fact_orders)
        self.assertEqual(fact_orders, distinct_orders)

    def test_referential_integrity(self) -> None:
        orphan_customers = self.con.execute(
            "SELECT COUNT(*) FROM analytics.fact_orders f LEFT JOIN analytics.dim_customers c ON f.customer_id = c.customer_id WHERE c.customer_id IS NULL"
        ).fetchone()[0]
        orphan_products = self.con.execute(
            "SELECT COUNT(*) FROM analytics.fact_order_items f LEFT JOIN analytics.dim_products p ON f.product_id = p.product_id WHERE p.product_id IS NULL"
        ).fetchone()[0]
        orphan_sellers = self.con.execute(
            "SELECT COUNT(*) FROM analytics.fact_order_items f LEFT JOIN analytics.dim_sellers s ON f.seller_id = s.seller_id WHERE s.seller_id IS NULL"
        ).fetchone()[0]
        orphan_order_dates = self.con.execute(
            "SELECT COUNT(*) FROM analytics.fact_orders f LEFT JOIN analytics.dim_date d ON f.purchase_date_key = d.date_key WHERE d.date_key IS NULL"
        ).fetchone()[0]
        orphan_item_dates = self.con.execute(
            "SELECT COUNT(*) FROM analytics.fact_order_items f LEFT JOIN analytics.dim_date d ON f.purchase_date_key = d.date_key WHERE d.date_key IS NULL"
        ).fetchone()[0]
        self.assertEqual(orphan_customers, 0)
        self.assertEqual(orphan_products, 0)
        self.assertEqual(orphan_sellers, 0)
        self.assertEqual(orphan_order_dates, 0)
        self.assertEqual(orphan_item_dates, 0)

    def test_rfm_scores_within_valid_bounds(self) -> None:
        invalid_scores = self.con.execute(
            """
            SELECT COUNT(*) FROM analytics.mart_rfm_segments
            WHERE r_score NOT BETWEEN 1 AND 5
               OR f_score NOT BETWEEN 1 AND 5
               OR m_score NOT BETWEEN 1 AND 5
            """
        ).fetchone()[0]
        self.assertEqual(invalid_scores, 0)

    def test_cohort_observable_grid_and_month_zero(self) -> None:
        cohort_df = self.con.execute("SELECT * FROM analytics.mart_cohort_retention").df()
        _assert_cohort_observable_grid(self, cohort_df)
        jan_m9 = cohort_df[(cohort_df["cohort_label"] == "2017-01") & (cohort_df["month_number"] == 9)]
        self.assertEqual(len(jan_m9), 1)
        self.assertEqual(int(jan_m9["retained_customers"].iloc[0]), 0)
        self.assertEqual(float(jan_m9["retention_rate_pct"].iloc[0]), 0.00)


class TestCommittedParquetMarts(unittest.TestCase):
    """Validate the lightweight committed Parquet marts used by Streamlit Cloud fallback."""

    def test_parquet_marts_schema_shares_and_non_negative_revenue(self) -> None:
        expected_cols = {
            "mart_monthly_kpis": {"purchase_month", "year", "quarter", "weekend_order_share_pct", "total_orders", "total_revenue"},
            "mart_cohort_retention": {"cohort_month", "cohort_label", "month_number", "retention_rate_pct"},
            "mart_rfm_segments": {"customer_unique_id", "frequency", "monetary", "customer_segment"},
            "mart_delivery_impact": {"delivery_bucket", "total_orders", "order_share_pct", "total_revenue", "avg_review_score"},
            "mart_delivery_impact_by_state": {"customer_state", "delivery_bucket", "total_orders", "state_total_orders", "avg_review_score"},
            "mart_category_performance": {"category_english", "total_revenue", "revenue_share_pct", "revenue_rank"},
            "mart_state_logistics": {"state", "total_orders", "total_revenue", "late_delivery_pct"},
        }

        for mart_name, required_cols in expected_cols.items():
            parquet_path = MARTS_DIR / f"{mart_name}.parquet"
            self.assertTrue(parquet_path.is_file(), f"Missing committed Parquet mart: {parquet_path}")
            df = pd.read_parquet(parquet_path)
            self.assertGreater(len(df), 0, f"{mart_name}.parquet should not be empty")
            self.assertTrue(required_cols.issubset(df.columns), f"{mart_name}.parquet missing expected columns")

            if "total_revenue" in df.columns:
                self.assertTrue((df["total_revenue"] >= 0).all(), f"Negative total_revenue in {mart_name}")
            if "monetary" in df.columns:
                self.assertTrue((df["monetary"] >= 0).all(), f"Negative monetary in {mart_name}")

        delivery_df = pd.read_parquet(MARTS_DIR / "mart_delivery_impact.parquet")
        self.assertAlmostEqual(float(delivery_df["order_share_pct"].sum()), 100.0, delta=0.5)

        cat_df = pd.read_parquet(MARTS_DIR / "mart_category_performance.parquet")
        self.assertAlmostEqual(float(cat_df["revenue_share_pct"].sum()), 100.0, delta=0.5)

        cohort_df = pd.read_parquet(MARTS_DIR / "mart_cohort_retention.parquet")
        _assert_cohort_observable_grid(self, cohort_df)
        self.assertEqual(cohort_df["cohort_label"].nunique(), 20)


if __name__ == "__main__":
    unittest.main()
