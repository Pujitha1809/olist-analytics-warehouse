"""Build downstream analytics marts, export Parquet snapshots, and print executive summaries."""

from __future__ import annotations

import argparse
from pathlib import Path
import duckdb

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "olist_warehouse.duckdb"
SQL_PATH = BASE_DIR / "sql" / "02_analytics_marts.sql"
MARTS_DIR = BASE_DIR / "data" / "marts"

ANALYTICS_MARTS: tuple[str, ...] = (
    "mart_monthly_kpis",
    "mart_cohort_retention",
    "mart_rfm_segments",
    "mart_delivery_impact",
    "mart_category_performance",
    "mart_state_logistics",
)


def export_marts_to_parquet(
    con: duckdb.DuckDBPyConnection, marts_dir: Path = MARTS_DIR
) -> dict[str, int]:
    """Export all analytics marts as ZSTD-compressed Parquet files for lightweight deployment."""
    marts_dir.mkdir(parents=True, exist_ok=True)
    sizes_bytes: dict[str, int] = {}

    print("\nExporting analytics marts to Parquet...")
    for mart_name in ANALYTICS_MARTS:
        out_path = marts_dir / f"{mart_name}.parquet"
        con.execute(
            f"""
            COPY (SELECT * FROM analytics.{mart_name})
            TO '{out_path.as_posix()}'
            (FORMAT PARQUET, COMPRESSION ZSTD);
            """
        )
        size = out_path.stat().st_size
        sizes_bytes[mart_name] = size
        print(f"   - {out_path.relative_to(BASE_DIR)}: {size / 1024:,.1f} KB")

    total_kb = sum(sizes_bytes.values()) / 1024
    print(f"   Total Parquet bundle size: {total_kb / 1024:.2f} MB ({total_kb:,.1f} KB)")
    return sizes_bytes


def build_marts(
    db_path: Path = DB_PATH,
    sql_path: Path = SQL_PATH,
    marts_dir: Path = MARTS_DIR,
) -> None:
    """Execute analytics marts SQL, export Parquet snapshots, and display summary metrics."""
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

        export_marts_to_parquet(con, marts_dir=marts_dir)
    finally:
        con.close()

    print("\nAnalytics marts ready!")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Olist analytics marts.")
    parser.add_argument("--db-path", type=Path, default=DB_PATH, help="Target DuckDB path.")
    parser.add_argument(
        "--marts-dir",
        type=Path,
        default=MARTS_DIR,
        help="Output directory for exported Parquet marts.",
    )
    args = parser.parse_args()
    build_marts(db_path=args.db_path, marts_dir=args.marts_dir)


if __name__ == "__main__":
    main()
