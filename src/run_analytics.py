from pathlib import Path
import duckdb

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "olist_warehouse.duckdb"
SQL_PATH = BASE_DIR / "sql" / "02_analytics_marts.sql"

def build_marts():
    con = duckdb.connect(str(DB_PATH))
    print("Building analytics marts...")
    con.execute(SQL_PATH.read_text(encoding="utf-8"))

    print("\n--- 1. Delivery Delay Impact on Review Scores ---")
    print(con.execute("SELECT * FROM analytics.mart_delivery_impact").df().to_string(index=False))

    print("\n--- 2. RFM Customer Segment Summary ---")
    print(con.execute("""
        SELECT
            customer_segment,
            COUNT(*) AS customers,
            ROUND(SUM(monetary), 2) AS total_revenue,
            ROUND(AVG(monetary), 2) AS avg_ltv
        FROM analytics.mart_rfm_segments
        GROUP BY customer_segment
        ORDER BY total_revenue DESC
    """).df().to_string(index=False))

    con.close()
    print("\nAnalytics marts ready!")

if __name__ == "__main__":
    build_marts()