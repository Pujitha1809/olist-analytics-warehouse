"""Build downstream analytics marts and print executive summary tables."""

from __future__ import annotations

import argparse
from pathlib import Path
import duckdb

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "olist_warehouse.duckdb"
SQL_PATH = BASE_DIR / "sql" / "02_analytics_marts.sql"


def build_marts(db_path: Path = DB_PATH, sql_path: Path = SQL_PATH) -> None:
    """Execute analytics marts SQL and display summary metrics."""
    if not db_path.is_file():
        raise FileNotFoundError(
            f"Warehouse database not found at {db_path}. Run `python src/build_warehouse.py` first."
        )

    con = duckdb.connect(str(db_path))
    try:
        print("Building analytics marts...")
        con.execute(sql_path.read_text(encoding="utf-8"))

        print("\n--- 1. Delivery Delay Impact on Review Scores ---")
        print(
            con.execute("SELECT * FROM analytics.mart_delivery_impact")
            .df()
            .to_string(index=False)
        )

        print("\n--- 2. RFM Customer Segment Summary ---")
        print(
            con.execute(
                """
                SELECT
                    customer_segment,
                    COUNT(*) AS customers,
                    ROUND(SUM(monetary), 2) AS total_revenue,
                    ROUND(AVG(monetary), 2) AS avg_ltv,
                    ROUND(AVG(recency_days), 1) AS avg_recency_days
                FROM analytics.mart_rfm_segments
                GROUP BY customer_segment
                ORDER BY total_revenue DESC
                """
            )
            .df()
            .to_string(index=False)
        )

        print("\n--- 3. Top 10 Product Categories by Revenue ---")
        print(
            con.execute(
                """
                SELECT
                    revenue_rank,
                    category_english,
                    total_orders,
                    total_revenue,
                    revenue_share_pct,
                    avg_review_score,
                    late_delivery_pct
                FROM analytics.mart_category_performance
                ORDER BY revenue_rank
                LIMIT 10
                """
            )
            .df()
            .to_string(index=False)
        )

        print("\n--- 4. Top 10 States by Revenue & Logistics SLA ---")
        print(
            con.execute(
                """
                SELECT
                    state,
                    total_orders,
                    total_revenue,
                    avg_freight_value,
                    avg_delivery_days,
                    late_delivery_pct,
                    avg_review_score
                FROM analytics.mart_state_logistics
                ORDER BY total_revenue DESC
                LIMIT 10
                """
            )
            .df()
            .to_string(index=False)
        )
    finally:
        con.close()

    print("\nAnalytics marts ready!")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Olist analytics marts.")
    parser.add_argument("--db-path", type=Path, default=DB_PATH, help="Target DuckDB path.")
    args = parser.parse_args()
    build_marts(db_path=args.db_path)


if __name__ == "__main__":
    main()
