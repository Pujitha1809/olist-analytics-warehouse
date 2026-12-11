"""Build downstream analytics marts, reconcile totals, export Parquet/CSV snapshots, and print summaries."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import duckdb

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "olist_warehouse.duckdb"
SQL_PATH = BASE_DIR / "sql" / "02_analytics_marts.sql"
MARTS_DIR = BASE_DIR / "data" / "marts"
CSV_DIR = BASE_DIR / "data" / "marts_csv"

ANALYTICS_MARTS: tuple[str, ...] = (
    "mart_monthly_kpis",
    "mart_cohort_retention",
    "mart_rfm_segments",
    "mart_delivery_impact",
    "mart_delivery_impact_by_state",
    "mart_category_performance",
    "mart_state_logistics",
)


def run_mart_reconciliation_checks(con: duckdb.DuckDBPyConnection) -> list[tuple[str, int]]:
    """Verify mart aggregates reconcile back to the underlying Star Schema fact tables."""
    checks: dict[str, str] = {
        "Reconcile mart_monthly_kpis revenue vs delivered fact_orders in window": """
            SELECT CASE
                WHEN ABS(
                    (SELECT COALESCE(SUM(total_revenue), 0.0) FROM analytics.mart_monthly_kpis)
                    - (
                        SELECT COALESCE(SUM(total_payment_value), 0.0)
                        FROM analytics.fact_orders
                        WHERE order_status = 'delivered'
                          AND purchase_month >= DATE '2017-01-01'
                          AND purchase_month <= DATE '2018-08-01'
                    )
                ) > 0.50 THEN 1 ELSE 0
            END
        """,
    }

    results: list[tuple[str, int]] = []
    print("\nRunning Mart Reconciliation Checks...")
    for check_name, query in checks.items():
        issues = int(con.execute(query).fetchone()[0])
        status = "PASS" if issues == 0 else f"FAIL ({issues})"
        print(f"   [{status}] {check_name}")
        results.append((check_name, issues))
    return results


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
        print(f"   - {out_path.name}: {size / 1024:,.1f} KB")

    total_kb = sum(sizes_bytes.values()) / 1024
    print(f"   Total Parquet bundle size: {total_kb / 1024:.2f} MB ({total_kb:,.1f} KB)")
    return sizes_bytes


def export_marts_to_csv(
    con: duckdb.DuckDBPyConnection, csv_dir: Path = CSV_DIR
) -> dict[str, int]:
    """Export all analytics marts as CSV files for BI tools such as Power BI and Tableau."""
    csv_dir.mkdir(parents=True, exist_ok=True)
    sizes_bytes: dict[str, int] = {}

    print("\nExporting analytics marts to CSV...")
    for mart_name in ANALYTICS_MARTS:
        out_path = csv_dir / f"{mart_name}.csv"
        con.execute(
            f"""
            COPY (SELECT * FROM analytics.{mart_name})
            TO '{out_path.as_posix()}'
            (HEADER, DELIMITER ',');
            """
        )
        size = out_path.stat().st_size
        sizes_bytes[mart_name] = size
        print(f"   - {out_path.name}: {size / 1024:,.1f} KB")

    total_kb = sum(sizes_bytes.values()) / 1024
    print(f"   Total CSV bundle size: {total_kb / 1024:.2f} MB ({total_kb:,.1f} KB)")
    return sizes_bytes


def build_marts(
    db_path: Path = DB_PATH,
    sql_path: Path = SQL_PATH,
    marts_dir: Path = MARTS_DIR,
    export_csv: bool = False,
    csv_dir: Path = CSV_DIR,
    strict: bool = True,
) -> int:
    """Execute analytics marts SQL, verify reconciliation, export snapshots, and print summaries."""
    if not db_path.is_file():
        raise FileNotFoundError(
            f"Warehouse database not found at {db_path}. Run `python src/build_warehouse.py` first."
        )

    con = duckdb.connect(str(db_path))
    try:
        print("Building analytics marts...")
        con.execute(sql_path.read_text(encoding="utf-8"))

        dq_results = run_mart_reconciliation_checks(con)
        failed = [name for name, issues in dq_results if issues > 0]
        if failed and strict:
            print(f"ERROR: Mart reconciliation failed: {', '.join(failed)}", file=sys.stderr)
            return 1

        print("\n--- 1. Delivery Delay vs. Review Score (All Delivered Orders) ---")
        print(
            con.execute("SELECT * FROM analytics.mart_delivery_impact")
            .df()
            .to_string(index=False)
        )

        print("\n--- 2. Delivery Delay vs. Review Score (Top 5 States Confounder Check) ---")
        print(
            con.execute(
                """
                WITH top5 AS (
                    SELECT DISTINCT customer_state, state_total_orders
                    FROM analytics.mart_delivery_impact_by_state
                    ORDER BY state_total_orders DESC
                    LIMIT 5
                )
                SELECT
                    s.customer_state,
                    s.delivery_bucket,
                    s.total_orders,
                    s.avg_review_score,
                    s.low_rating_pct
                FROM analytics.mart_delivery_impact_by_state s
                JOIN top5 t ON s.customer_state = t.customer_state
                ORDER BY t.state_total_orders DESC, s.customer_state, s.delivery_bucket
                """
            )
            .df()
            .to_string(index=False)
        )

        print("\n--- 3. RFM Customer Segment Summary ---")
        print(
            con.execute(
                """
                SELECT
                    customer_segment,
                    COUNT(*) AS customers,
                    SUM(CASE WHEN frequency >= 2 THEN 1 ELSE 0 END) AS repeat_customers,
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

        print("\n--- 4. Top 10 Product Categories by Revenue ---")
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

        print("\n--- 5. Top 10 States by Revenue & Logistics SLA ---")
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
        if export_csv:
            export_marts_to_csv(con, csv_dir=csv_dir)
    finally:
        con.close()

    print("\nAnalytics marts ready!")
    return 0


def main() -> None:
    """CLI entry point for building marts and exporting Parquet/CSV snapshots."""
    parser = argparse.ArgumentParser(description="Build Olist analytics marts.")
    parser.add_argument("--db-path", type=Path, default=DB_PATH, help="Target DuckDB path.")
    parser.add_argument(
        "--marts-dir",
        type=Path,
        default=MARTS_DIR,
        help="Output directory for exported Parquet marts.",
    )
    parser.add_argument(
        "--export-csv",
        action="store_true",
        help="Also export all analytics marts as CSV files in data/marts_csv/.",
    )
    parser.add_argument(
        "--csv-dir",
        type=Path,
        default=CSV_DIR,
        help="Output directory for exported CSV marts when --export-csv is passed.",
    )
    args = parser.parse_args()
    raise SystemExit(
        build_marts(
            db_path=args.db_path,
            marts_dir=args.marts_dir,
            export_csv=args.export_csv,
            csv_dir=args.csv_dir,
        )
    )


if __name__ == "__main__":
    main()
