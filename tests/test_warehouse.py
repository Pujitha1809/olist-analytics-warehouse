"""Automated warehouse integrity and mart validation tests."""

from pathlib import Path
import unittest
import duckdb

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "olist_warehouse.duckdb"


class TestOlistWarehouse(unittest.TestCase):
    """Verify Star Schema grain, referential integrity, and mart invariants."""

    @classmethod
    def setUpClass(cls) -> None:
        if not DB_PATH.is_file():
            raise FileNotFoundError(
                f"DuckDB file missing at {DB_PATH}. Run build_warehouse.py and run_analytics.py first."
            )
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
            "mart_monthly_kpis",
            "mart_cohort_retention",
            "mart_rfm_segments",
            "mart_delivery_impact",
            "mart_category_performance",
            "mart_state_logistics",
        ]
        for tbl in expected_tables:
            count = self.con.execute(
                f"SELECT COUNT(*) FROM analytics.{tbl}"
            ).fetchone()[0]
            self.assertGreater(count, 0, f"analytics.{tbl} should not be empty")

    def test_no_fan_out_in_fact_orders(self) -> None:
        raw_orders = self.con.execute("SELECT COUNT(*) FROM raw.orders").fetchone()[0]
        fact_orders = self.con.execute("SELECT COUNT(*) FROM analytics.fact_orders").fetchone()[0]
        distinct_orders = self.con.execute(
            "SELECT COUNT(DISTINCT order_id) FROM analytics.fact_orders"
        ).fetchone()[0]
        self.assertEqual(raw_orders, fact_orders)
        self.assertEqual(fact_orders, distinct_orders)

    def test_referential_integrity(self) -> None:
        orphan_customers = self.con.execute(
            """
            SELECT COUNT(*) FROM analytics.fact_orders f
            LEFT JOIN analytics.dim_customers c ON f.customer_id = c.customer_id
            WHERE c.customer_id IS NULL
            """
        ).fetchone()[0]
        orphan_products = self.con.execute(
            """
            SELECT COUNT(*) FROM analytics.fact_order_items f
            LEFT JOIN analytics.dim_products p ON f.product_id = p.product_id
            WHERE p.product_id IS NULL
            """
        ).fetchone()[0]
        orphan_sellers = self.con.execute(
            """
            SELECT COUNT(*) FROM analytics.fact_order_items f
            LEFT JOIN analytics.dim_sellers s ON f.seller_id = s.seller_id
            WHERE s.seller_id IS NULL
            """
        ).fetchone()[0]
        self.assertEqual(orphan_customers, 0)
        self.assertEqual(orphan_products, 0)
        self.assertEqual(orphan_sellers, 0)

    def test_late_delivery_flag_matches_delay_days(self) -> None:
        mismatches = self.con.execute(
            """
            SELECT COUNT(*) FROM analytics.fact_orders
            WHERE delivery_delay_days IS NOT NULL
              AND is_late_delivery != CASE WHEN delivery_delay_days > 0 THEN 1 ELSE 0 END
            """
        ).fetchone()[0]
        self.assertEqual(mismatches, 0)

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

    def test_cohort_month_zero_is_100_percent(self) -> None:
        bad_m0 = self.con.execute(
            """
            SELECT COUNT(*) FROM analytics.mart_cohort_retention
            WHERE month_number = 0 AND retention_rate_pct != 100.00
            """
        ).fetchone()[0]
        self.assertEqual(bad_m0, 0)


if __name__ == "__main__":
    unittest.main()
