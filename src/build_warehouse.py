from pathlib import Path
import duckdb

BASE_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = BASE_DIR / "data" / "raw"
DB_PATH = BASE_DIR / "data" / "olist_warehouse.duckdb"
SQL_PATH = BASE_DIR / "sql" / "01_star_schema.sql"

RAW_TABLES = {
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

def run_pipeline():
    con = duckdb.connect(str(DB_PATH))
    con.execute("CREATE SCHEMA IF NOT EXISTS raw;")

    print("1. Ingesting 9 raw CSVs into DuckDB...")
    for table_name, filename in RAW_TABLES.items():
        csv_path = (RAW_DIR / filename).as_posix()
        con.execute(f"""
            CREATE OR REPLACE TABLE raw.{table_name} AS
            SELECT * FROM read_csv_auto('{csv_path}', header=True);
        """)
        count = con.execute(f"SELECT COUNT(*) FROM raw.{table_name}").fetchone()[0]
        print(f"   - raw.{table_name}: {count:,} rows")

    print("\n2. Building Star Schema (analytics schema)...")
    sql_script = SQL_PATH.read_text(encoding="utf-8")
    con.execute(sql_script)

    for tbl in ["dim_customers", "dim_products", "fact_order_items", "fact_orders"]:
        count = con.execute(f"SELECT COUNT(*) FROM analytics.{tbl}").fetchone()[0]
        print(f"   - analytics.{tbl}: {count:,} rows")

    print("\n3. Running Automated Data Quality Checks...")
    checks = {
        "No duplicate order_id in fact_orders": """
            SELECT COUNT(*) - COUNT(DISTINCT order_id) FROM analytics.fact_orders
        """,
        "No negative item prices": """
            SELECT COUNT(*) FROM analytics.fact_order_items WHERE item_price < 0
        """,
        "No orphan customer_id in fact_orders": """
            SELECT COUNT(*) FROM analytics.fact_orders f
            LEFT JOIN analytics.dim_customers c ON f.customer_id = c.customer_id
            WHERE c.customer_id IS NULL
        """,
        "Orders with impossible delivery dates (delivered before purchase)": """
            SELECT COUNT(*) FROM analytics.fact_orders
            WHERE delivered_ts IS NOT NULL AND delivered_ts < purchase_ts
        """,
    }

    for check_name, query in checks.items():
        issues = con.execute(query).fetchone()[0]
        status = "PASS" if issues == 0 else f"WARN ({issues} rows)"
        print(f"   [{status}] {check_name}")

    con.close()
    print(f"\nWarehouse successfully built at: {DB_PATH}")

if __name__ == "__main__":
    run_pipeline()