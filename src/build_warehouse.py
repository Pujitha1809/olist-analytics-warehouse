"""ETL pipeline to ingest Olist raw CSVs into DuckDB and build the analytics Star Schema."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import duckdb

BASE_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = BASE_DIR / "data" / "raw"
DB_PATH = BASE_DIR / "data" / "olist_warehouse.duckdb"
SQL_PATH = BASE_DIR / "sql" / "01_star_schema.sql"

RAW_TABLES: dict[str, str] = {
    "customers": "olist_customers_dataset.csv",
    "geolocation": "olist_geolocation_dataset.csv",
    "order_items": "olist_order_items_dataset.csv",
    "order_payments": "olist_order_payments_dataset.csv",
    "order_reviews": "olist_order_reviews_dataset.csv",
    "orders": "olist_orders_dataset.csv",
    "products": "olist_products_dataset.csv",
    "sellers": "olist_sellers_dataset.csv",
    "category_translation": "product_category_name_translation.csv",
}

STAR_SCHEMA_TABLES: tuple[str, ...] = (
    "dim_customers",
    "dim_sellers",
    "dim_products",
    "dim_geolocation",
    "dim_date",
    "fact_order_items",
    "fact_orders",
)


def validate_raw_files(raw_dir: Path) -> None:
    """Ensure all expected raw CSV files exist before starting ingestion."""
    missing = [
        filename
        for filename in RAW_TABLES.values()
        if not (raw_dir / filename).is_file()
    ]
    if missing:
        raise FileNotFoundError(
            f"Missing raw dataset file(s) in {raw_dir}: {', '.join(missing)}"
        )


def ingest_raw_tables(con: duckdb.DuckDBPyConnection, raw_dir: Path) -> dict[str, int]:
    """Load the 9 raw Olist CSV datasets into the DuckDB `raw` schema."""
    con.execute("CREATE SCHEMA IF NOT EXISTS raw;")
    row_counts: dict[str, int] = {}

    for table_name, filename in RAW_TABLES.items():
        csv_path = (raw_dir / filename).as_posix()
        con.execute(
            f"""
            CREATE OR REPLACE TABLE raw.{table_name} AS
            SELECT * FROM read_csv_auto('{csv_path}', header=True);
            """
        )
        count = con.execute(f"SELECT COUNT(*) FROM raw.{table_name}").fetchone()[0]
        row_counts[table_name] = count
        print(f"   - raw.{table_name}: {count:,} rows")

    return row_counts


def build_star_schema(con: duckdb.DuckDBPyConnection, sql_path: Path) -> dict[str, int]:
    """Execute the Star Schema DDL script and return table row counts."""
    sql_script = sql_path.read_text(encoding="utf-8")
    con.execute(sql_script)

    row_counts: dict[str, int] = {}
    for tbl in STAR_SCHEMA_TABLES:
        count = con.execute(f"SELECT COUNT(*) FROM analytics.{tbl}").fetchone()[0]
        row_counts[tbl] = count
        print(f"   - analytics.{tbl}: {count:,} rows")

    return row_counts


def run_quality_checks(con: duckdb.DuckDBPyConnection) -> list[tuple[str, int]]:
    """Run automated data quality and reconciliation checks against the Star Schema."""
    checks: dict[str, str] = {
        "No duplicate order_id in fact_orders": """
            SELECT COUNT(*) - COUNT(DISTINCT order_id) FROM analytics.fact_orders
        """,
        "No duplicate zip_code in dim_geolocation": """
            SELECT COUNT(*) - COUNT(DISTINCT zip_code) FROM analytics.dim_geolocation
        """,
        "No negative item prices or freight values": """
            SELECT COUNT(*) FROM analytics.fact_order_items
            WHERE item_price < 0 OR freight_value < 0
        """,
        "No orphan customer_id in fact_orders": """
            SELECT COUNT(*) FROM analytics.fact_orders f
            LEFT JOIN analytics.dim_customers c ON f.customer_id = c.customer_id
            WHERE c.customer_id IS NULL
        """,
        "No orphan product_id in fact_order_items": """
            SELECT COUNT(*) FROM analytics.fact_order_items f
            LEFT JOIN analytics.dim_products p ON f.product_id = p.product_id
            WHERE p.product_id IS NULL
        """,
        "No orphan seller_id in fact_order_items": """
            SELECT COUNT(*) FROM analytics.fact_order_items f
            LEFT JOIN analytics.dim_sellers s ON f.seller_id = s.seller_id
            WHERE s.seller_id IS NULL
        """,
        "No orphan purchase_date_key in fact_orders": """
            SELECT COUNT(*) FROM analytics.fact_orders f
            LEFT JOIN analytics.dim_date d ON f.purchase_date_key = d.date_key
            WHERE d.date_key IS NULL
        """,
        "No orphan purchase_date_key in fact_order_items": """
            SELECT COUNT(*) FROM analytics.fact_order_items f
            LEFT JOIN analytics.dim_date d ON f.purchase_date_key = d.date_key
            WHERE d.date_key IS NULL
        """,
        "Orders with impossible delivery dates (delivered before purchase)": """
            SELECT COUNT(*) FROM analytics.fact_orders
            WHERE delivered_ts IS NOT NULL AND delivered_ts < purchase_ts
        """,
        "Reconcile item price: fact_orders vs fact_order_items": """
            SELECT CASE
                WHEN ABS(
                    (SELECT COALESCE(SUM(total_item_price), 0.0) FROM analytics.fact_orders)
                    - (SELECT COALESCE(SUM(item_price), 0.0) FROM analytics.fact_order_items)
                ) > 0.01 THEN 1 ELSE 0
            END
        """,
        "Reconcile payment value: fact_orders vs raw.order_payments": """
            SELECT CASE
                WHEN ABS(
                    (SELECT COALESCE(SUM(total_payment_value), 0.0) FROM analytics.fact_orders)
                    - (SELECT COALESCE(SUM(payment_value), 0.0) FROM raw.order_payments)
                ) > 0.01 THEN 1 ELSE 0
            END
        """,
    }

    results: list[tuple[str, int]] = []
    for check_name, query in checks.items():
        issues = int(con.execute(query).fetchone()[0])
        status = "PASS" if issues == 0 else f"FAIL ({issues})"
        print(f"   [{status}] {check_name}")
        results.append((check_name, issues))

    return results


def run_pipeline(
    db_path: Path = DB_PATH,
    raw_dir: Path = RAW_DIR,
    sql_path: Path = SQL_PATH,
    strict: bool = True,
) -> int:
    """Run full ingestion, Star Schema creation, and data quality validation."""
    validate_raw_files(raw_dir)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(db_path))
    try:
        print("1. Ingesting 9 raw CSVs into DuckDB...")
        ingest_raw_tables(con, raw_dir)

        print("\n2. Building Star Schema (analytics schema)...")
        build_star_schema(con, sql_path)

        print("\n3. Running Automated Data Quality Checks...")
        dq_results = run_quality_checks(con)
    finally:
        con.close()

    failed = [name for name, issues in dq_results if issues > 0]
    print(f"\nWarehouse successfully built at: {db_path}")
    if failed:
        msg = f"Data quality check(s) failed: {', '.join(failed)}"
        if strict:
            print(f"ERROR: {msg}", file=sys.stderr)
            return 1
        print(f"WARNING: {msg}")
    return 0


def main() -> None:
    """CLI entry point for building the DuckDB warehouse."""
    parser = argparse.ArgumentParser(description="Build the Olist DuckDB Star Schema.")
    parser.add_argument("--db-path", type=Path, default=DB_PATH, help="Target DuckDB path.")
    parser.add_argument(
        "--non-strict",
        action="store_true",
        help="Return exit code 0 even if a data quality check flags issues.",
    )
    args = parser.parse_args()
    raise SystemExit(run_pipeline(db_path=args.db_path, strict=not args.non_strict))


if __name__ == "__main__":
    main()
