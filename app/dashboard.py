"""Interactive Streamlit dashboard for the Olist DuckDB Analytics Warehouse."""

from pathlib import Path
import duckdb
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(
    page_title="Olist E-Commerce Analytics & Revenue Simulator",
    page_icon="📊",
    layout="wide",
)

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "olist_warehouse.duckdb"
MARTS_DIR = Path(__file__).resolve().parent.parent / "data" / "marts"


@st.cache_data
def load_marts(
    prefer_duckdb: bool = True,
) -> tuple[
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    float,
    str,
]:
    """Load pre-aggregated analytics marts from DuckDB locally or Parquet marts on Cloud."""
    if prefer_duckdb and DB_PATH.is_file():
        con = duckdb.connect(str(DB_PATH), read_only=True)
        try:
            monthly = con.execute("SELECT * FROM analytics.mart_monthly_kpis ORDER BY purchase_month").df()
            cohorts = con.execute("SELECT * FROM analytics.mart_cohort_retention ORDER BY cohort_month, month_number").df()
            rfm = con.execute(
                """
                SELECT
                    customer_segment,
                    COUNT(*) AS customers,
                    CAST(SUM(CASE WHEN frequency >= 2 THEN 1 ELSE 0 END) AS BIGINT) AS repeat_customers,
                    ROUND(SUM(monetary), 2) AS total_revenue,
                    ROUND(AVG(monetary), 2) AS avg_ltv,
                    ROUND(AVG(recency_days), 1) AS avg_recency_days,
                    ROUND(AVG(avg_review_score), 2) AS avg_review_score
                FROM analytics.mart_rfm_segments
                GROUP BY customer_segment
                ORDER BY total_revenue DESC
                """
            ).df()
            observed_repeat_rate = float(
                con.execute(
                    """
                    SELECT ROUND(SUM(CASE WHEN frequency >= 2 THEN 1 ELSE 0 END) * 100.0 / COUNT(*), 2)
                    FROM analytics.mart_rfm_segments
                    """
                ).fetchone()[0]
            )
            delivery = con.execute("SELECT * FROM analytics.mart_delivery_impact ORDER BY delivery_bucket").df()
            delivery_by_state = con.execute(
                """
                SELECT * FROM analytics.mart_delivery_impact_by_state
                ORDER BY state_total_orders DESC, customer_state, delivery_bucket
                """
            ).df()
            categories = con.execute("SELECT * FROM analytics.mart_category_performance ORDER BY revenue_rank").df()
            states = con.execute("SELECT * FROM analytics.mart_state_logistics ORDER BY total_revenue DESC").df()
        finally:
            con.close()
        return (
            monthly,
            cohorts,
            rfm,
            delivery,
            delivery_by_state,
            categories,
            states,
            observed_repeat_rate,
            "DuckDB Warehouse (Local)",
        )

    required_parquets = [
        "mart_monthly_kpis.parquet",
        "mart_cohort_retention.parquet",
        "mart_rfm_segments.parquet",
        "mart_delivery_impact.parquet",
        "mart_delivery_impact_by_state.parquet",
        "mart_category_performance.parquet",
        "mart_state_logistics.parquet",
    ]
    missing = [name for name in required_parquets if not (MARTS_DIR / name).is_file()]
    if missing:
        raise FileNotFoundError(
            f"Neither {DB_PATH} nor complete Parquet marts in {MARTS_DIR} were found. "
            f"Missing: {', '.join(missing)}. Run `python src/build_warehouse.py` and `python src/run_analytics.py`."
        )

    monthly = pd.read_parquet(MARTS_DIR / "mart_monthly_kpis.parquet").sort_values("purchase_month").reset_index(drop=True)
    monthly["purchase_month"] = pd.to_datetime(monthly["purchase_month"])

    cohorts = (
        pd.read_parquet(MARTS_DIR / "mart_cohort_retention.parquet")
        .sort_values(["cohort_month", "month_number"])
        .reset_index(drop=True)
    )
    cohorts["cohort_month"] = pd.to_datetime(cohorts["cohort_month"])

    rfm_raw = pd.read_parquet(MARTS_DIR / "mart_rfm_segments.parquet")
    observed_repeat_rate = round(float((rfm_raw["frequency"] >= 2).mean() * 100.0), 2)
    rfm_raw["is_repeat"] = (rfm_raw["frequency"] >= 2).astype("int64")
    rfm = (
        rfm_raw.groupby("customer_segment", as_index=False)
        .agg(
            customers=("customer_unique_id", "count"),
            repeat_customers=("is_repeat", "sum"),
            total_revenue=("monetary", "sum"),
            avg_ltv=("monetary", "mean"),
            avg_recency_days=("recency_days", "mean"),
            avg_review_score=("avg_review_score", "mean"),
        )
        .sort_values("total_revenue", ascending=False)
        .reset_index(drop=True)
    )
    rfm["total_revenue"] = rfm["total_revenue"].round(2)
    rfm["avg_ltv"] = rfm["avg_ltv"].round(2)
    rfm["avg_recency_days"] = rfm["avg_recency_days"].round(1)
    rfm["avg_review_score"] = rfm["avg_review_score"].round(2)

    delivery = pd.read_parquet(MARTS_DIR / "mart_delivery_impact.parquet").sort_values("delivery_bucket").reset_index(drop=True)
    delivery_by_state = (
        pd.read_parquet(MARTS_DIR / "mart_delivery_impact_by_state.parquet")
        .sort_values(["state_total_orders", "customer_state", "delivery_bucket"], ascending=[False, True, True])
        .reset_index(drop=True)
    )
    categories = pd.read_parquet(MARTS_DIR / "mart_category_performance.parquet").sort_values("revenue_rank").reset_index(drop=True)
    states = pd.read_parquet(MARTS_DIR / "mart_state_logistics.parquet").sort_values("total_revenue", ascending=False).reset_index(drop=True)
    return (
        monthly,
        cohorts,
        rfm,
        delivery,
        delivery_by_state,
        categories,
        states,
        observed_repeat_rate,
        "Parquet Marts (Cloud Fallback)",
    )


(
    monthly_df,
    cohort_df,
    rfm_df,
    delivery_df,
    delivery_state_df,
    category_df,
    state_df,
    observed_repeat_rate_pct,
    data_source,
) = load_marts()
monthly_df["month_label"] = pd.to_datetime(monthly_df["purchase_month"]).dt.strftime("%Y-%m")

# --- SIDEBAR CONTROLS ---
with st.sidebar:
    st.header("⚙️ Dashboard Controls")
    month_options = monthly_df["month_label"].tolist()
    selected_range = st.select_slider(
        "Executive Period (Purchase Month)",
        options=month_options,
        value=(month_options[0], month_options[-1]),
    )
    top_n_categories = st.slider("Top Product Categories", min_value=5, max_value=20, value=12, step=1)
    exclude_m0 = st.checkbox(
        "Exclude Month 0 in Cohort Heatmap",
        value=True,
        help="Month 0 is always 100%; excluding it reveals the repeat-purchase gradient in Months 1–12.",
    )

    st.divider()
    st.subheader("🏛️ Warehouse Architecture")
    st.markdown(
        f"""
        - **Data Source:** {data_source}
        - **Engine:** DuckDB (Embedded OLAP)
        - **Raw Layer:** 9 Olist CSV datasets
        - **Star Schema:** 5 Dimensions, 2 Fact Tables
        - **Analytics Layer:** 7 Pre-Aggregated Marts
        - **Data Quality:** 11 warehouse checks + 1 mart reconciliation
        - **Scope:** Jan 2017 – Aug 2018 (Delivered)
        """
    )

filtered_monthly = monthly_df[
    (monthly_df["month_label"] >= selected_range[0])
    & (monthly_df["month_label"] <= selected_range[1])
].copy()

# --- HEADER & ORDER-WEIGHTED KPI ROW ---
st.title("Olist E-Commerce Data Warehouse & Revenue Simulator")
st.caption(
    "DuckDB Star Schema (7 Core Tables, 7 Analytics Marts) • SQL Window Functions • "
    "RFM & Cohort Retention • Geospatial Logistics • What-If Modeling"
)

total_rev = float(filtered_monthly["total_revenue"].sum())
total_orders = int(filtered_monthly["total_orders"].sum())
avg_aov = total_rev / total_orders if total_orders else 0.0
sla_count = int(filtered_monthly["delivered_with_sla_count"].sum())
weighted_late = (
    float(filtered_monthly["late_orders"].sum()) * 100.0 / sla_count if sla_count else 0.0
)
rev_count = int(filtered_monthly["reviewed_orders"].sum())
weighted_rating = (
    float((filtered_monthly["avg_review_score"] * filtered_monthly["reviewed_orders"]).sum()) / rev_count
    if rev_count
    else 0.0
)
weekend_share = (
    float(filtered_monthly["weekend_orders"].sum()) * 100.0 / total_orders if total_orders else 0.0
)

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Delivered Revenue", f"R$ {total_rev / 1e6:.2f}M")
c2.metric("Delivered Orders", f"{total_orders:,}")
c3.metric("Avg Order Value", f"R$ {avg_aov:.2f}")
c4.metric("Late Delivery Rate", f"{weighted_late:.2f}%")
c5.metric("Avg Review Score", f"{weighted_rating:.2f} / 5.0")
st.caption(f"{weekend_share:.1f}% of orders were placed on weekends")

tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "📈 Executive Overview",
    "🔥 Cohort Retention",
    "🎯 RFM & Delivery Impact",
    "🗺️ Categories & Logistics",
    "🧮 What-If Revenue Simulator",
])

# --- TAB 1: EXECUTIVE OVERVIEW ---
with tab1:
    col1, col2 = st.columns([2, 1])
    with col1:
        early_months = set(monthly_df["month_label"].head(3))
        mom_plot_df = filtered_monthly[~filtered_monthly["month_label"].isin(early_months)]

        fig_rev = go.Figure()
        fig_rev.add_trace(
            go.Bar(
                x=filtered_monthly["month_label"],
                y=filtered_monthly["total_revenue"],
                name="Revenue (R$)",
                marker_color="#00B4D8",
            )
        )
        fig_rev.add_trace(
            go.Scatter(
                x=mom_plot_df["month_label"],
                y=mom_plot_df["mom_revenue_growth_pct"],
                name="MoM Growth (%)",
                yaxis="y2",
                line=dict(color="#FFB703", width=2.5),
                mode="lines+markers",
            )
        )
        fig_rev.update_layout(
            title="Monthly Revenue & MoM Growth (%)",
            yaxis=dict(title="Revenue (R$)", automargin=True),
            yaxis2=dict(
                title="MoM Growth (%)",
                overlaying="y",
                side="right",
                tickformat=".0f",
                ticksuffix="%",
                showgrid=False,
                automargin=True,
            ),
            legend=dict(orientation="h", y=1.12),
            margin=dict(r=75),
            height=430,
        )
        st.plotly_chart(fig_rev, width="stretch")
        st.caption("MoM growth omitted for the first 3 months (very small order base)")

    with col2:
        fig_late = go.Figure()
        fig_late.add_trace(
            go.Scatter(
                x=filtered_monthly["month_label"],
                y=filtered_monthly["late_delivery_pct"],
                name="Late Delivery (%)",
                mode="lines+markers",
                line=dict(color="#EF476F", width=2.5),
            )
        )
        fig_late.add_trace(
            go.Scatter(
                x=filtered_monthly["month_label"],
                y=filtered_monthly["avg_review_score"],
                name="Avg Review Score",
                yaxis="y2",
                mode="lines+markers",
                line=dict(color="#06D6A0", width=2.5),
            )
        )
        fig_late.update_layout(
            title="Late Delivery Rate vs. Review Score",
            yaxis=dict(
                title="Late Orders (%)",
                tickformat=".0f",
                ticksuffix="%",
                automargin=True,
            ),
            yaxis2=dict(
                title="Avg Score (1–5)",
                overlaying="y",
                side="right",
                range=[3.0, 5.1],
                tickvals=[3.0, 3.5, 4.0, 4.5, 5.0],
                tickformat=".1f",
                showgrid=False,
                automargin=True,
            ),
            legend=dict(orientation="h", y=1.12),
            margin=dict(r=75),
            height=430,
        )
        st.plotly_chart(fig_late, width="stretch")

    with st.expander("View Monthly KPI Table (Joined with dim_date)"):
        display_monthly = filtered_monthly[
            [
                "month_label",
                "year",
                "quarter",
                "total_orders",
                "weekend_order_share_pct",
                "active_customers",
                "total_revenue",
                "avg_order_value",
                "mom_revenue_growth_pct",
                "avg_delivery_days",
                "late_delivery_pct",
                "avg_review_score",
            ]
        ].rename(
            columns={
                "month_label": "Month",
                "year": "Year",
                "quarter": "Quarter",
                "total_orders": "Orders",
                "weekend_order_share_pct": "Weekend Share (%)",
                "active_customers": "Active Customers",
                "total_revenue": "Revenue (R$)",
                "avg_order_value": "AOV (R$)",
                "mom_revenue_growth_pct": "MoM Growth (%)",
                "avg_delivery_days": "Avg Delivery (Days)",
                "late_delivery_pct": "Late Rate (%)",
                "avg_review_score": "Avg Review",
            }
        )
        st.dataframe(display_monthly, width="stretch", hide_index=True)

# --- TAB 2: COHORT RETENTION ---
with tab2:
    st.subheader("Monthly Customer Cohort Retention Matrix (%)")
    min_month_num = 1 if exclude_m0 else 0
    cohort_filtered = cohort_df[
        (cohort_df["month_number"] >= min_month_num) & (cohort_df["month_number"] <= 12)
    ].copy()
    all_cohorts = sorted(cohort_df["cohort_label"].unique().tolist())
    pivot = (
        cohort_filtered.pivot(
            index="cohort_label", columns="month_number", values="retention_rate_pct"
        )
        .reindex(index=all_cohorts)
    )
    cohort_labels = pivot.index.tolist()

    fig_cohort = px.imshow(
        pivot,
        text_auto=".2f",
        color_continuous_scale="Teal",
        aspect="auto",
        labels=dict(x="Months Since First Purchase", y="Cohort Month", color="Retention %"),
    )
    fig_cohort.update_yaxes(
        tickmode="array",
        tickvals=cohort_labels,
        ticktext=cohort_labels,
    )
    fig_cohort.update_layout(height=max(540, len(cohort_labels) * 28))
    st.plotly_chart(fig_cohort, width="stretch")
    st.caption(
        "Early cohorts contain only a few hundred customers, so a single returning customer can move "
        "a cell by 0.1-0.3 percentage points. Interpret individual cells with caution."
    )

    cohort_sizes = cohort_df[cohort_df["month_number"] == 0][["cohort_label", "cohort_size"]]
    fig_sizes = px.bar(
        cohort_sizes,
        x="cohort_label",
        y="cohort_size",
        title="New Acquired Customers by Monthly Cohort (Month 0)",
        color_discrete_sequence=["#00B4D8"],
        labels={"cohort_label": "Cohort Month", "cohort_size": "Acquired Customers"},
    )
    fig_sizes.update_layout(height=300)
    st.plotly_chart(fig_sizes, width="stretch")

    m1_rates = cohort_df[cohort_df["month_number"] == 1]["retention_rate_pct"]
    m1_min = float(m1_rates.min()) if not m1_rates.empty else 0.0
    m1_max = float(m1_rates.max()) if not m1_rates.empty else 0.0
    st.info(
        f"**Business Insight:** Month-1 repeat purchase rates hover below 1% (**{m1_min:.2f}%–{m1_max:.2f}%** "
        f"across cohorts, with an overall **{observed_repeat_rate_pct:.2f}%** multi-order customer rate), "
        "demonstrating that Olist operates primarily as a single-purchase acquisition marketplace. "
        "Testing post-delivery CRM retention campaigns is a natural hypothesis to evaluate."
    )

# --- TAB 3: RFM & DELIVERY IMPACT ---
with tab3:
    col1, col2 = st.columns(2)
    with col1:
        fig_rfm = px.bar(
            rfm_df,
            x="customer_segment",
            y="total_revenue",
            color="avg_ltv",
            text_auto=".2s",
            title="Revenue by RFM Customer Segment",
            color_continuous_scale="Tealgrn",
            labels={"customer_segment": "Segment", "total_revenue": "Total Revenue (R$)", "avg_ltv": "Avg LTV (R$)"},
        )
        fig_rfm.update_layout(height=430)
        st.plotly_chart(fig_rfm, width="stretch")

    with col2:
        fig_del = go.Figure()
        fig_del.add_trace(
            go.Bar(
                x=delivery_df["delivery_bucket"],
                y=delivery_df["low_rating_pct"],
                name="Low Rating % (1–2 Stars)",
                marker_color="#EF476F",
            )
        )
        fig_del.add_trace(
            go.Scatter(
                x=delivery_df["delivery_bucket"],
                y=delivery_df["avg_review_score"],
                name="Avg Review Score",
                yaxis="y2",
                line=dict(color="#06D6A0", width=3),
                mode="lines+markers",
            )
        )
        fig_del.update_layout(
            title="Delivery Delays Are Associated with Lower Customer Satisfaction",
            yaxis=dict(title="Low Rating (%)"),
            yaxis2=dict(title="Avg Score (1–5)", overlaying="y", side="right", range=[0, 5.2]),
            legend=dict(orientation="h", y=1.12),
            height=430,
        )
        st.plotly_chart(fig_del, width="stretch")

    st.caption(
        "**Segment Note — At-Risk VIPs:** Customers in the top-two Monetary quintiles (`m_score >= 4`) "
        "and bottom-two Recency quintiles (`r_score <= 2`); in this dataset, they are mostly high-spend "
        "one-time buyers inactive for 12+ months."
    )

    col_tbl1, col_tbl2 = st.columns(2)
    with col_tbl1:
        st.markdown("**RFM Segment Breakdown**")
        st.dataframe(rfm_df, width="stretch", hide_index=True)
    with col_tbl2:
        st.markdown("**Delivery SLA Association Breakdown**")
        st.dataframe(delivery_df, width="stretch", hide_index=True)

    st.divider()
    st.subheader("Confounder Check: Does the Rating Drop Hold Within Top 5 States?")
    top5_states = (
        delivery_state_df[["customer_state", "state_total_orders"]]
        .drop_duplicates()
        .sort_values("state_total_orders", ascending=False)
        .head(5)["customer_state"]
        .tolist()
    )
    top5_df = delivery_state_df[delivery_state_df["customer_state"].isin(top5_states)].copy()
    fig_conf = px.line(
        top5_df,
        x="delivery_bucket",
        y="avg_review_score",
        color="customer_state",
        markers=True,
        title="Avg Review Score by Delivery Bucket Within Top 5 States by Orders",
        labels={
            "delivery_bucket": "Delivery SLA Bucket",
            "avg_review_score": "Avg Review Score (1–5)",
            "customer_state": "State",
        },
    )
    fig_conf.update_layout(height=380, yaxis=dict(range=[1.0, 5.0]))
    st.plotly_chart(fig_conf, width="stretch")
    st.caption(
        "Controlling for customer state confirms the negative association persists within each of the top 5 "
        "states (`SP`, `RJ`, `MG`, `RS`, `PR`), indicating it is not solely an artifact of regional mix."
    )

# --- TAB 4: CATEGORIES & REGIONAL LOGISTICS ---
with tab4:
    col1, col2 = st.columns(2)
    with col1:
        top_cats = category_df.head(top_n_categories).sort_values("total_revenue", ascending=True)
        fig_cat = px.bar(
            top_cats,
            x="total_revenue",
            y="category_english",
            orientation="h",
            color="avg_review_score",
            text_auto=".2s",
            color_continuous_scale="Tealgrn",
            title=f"Top {top_n_categories} Product Categories by Revenue",
            labels={
                "total_revenue": "Total Revenue (R$)",
                "category_english": "Category",
                "avg_review_score": "Avg Review",
            },
        )
        fig_cat.update_layout(height=480)
        st.plotly_chart(fig_cat, width="stretch")

    with col2:
        geo_states = state_df.dropna(subset=["state_lat", "state_lng"]).copy()
        fig_map = px.scatter_geo(
            geo_states,
            lat="state_lat",
            lon="state_lng",
            size="total_revenue",
            color="late_delivery_pct",
            hover_name="state",
            hover_data={
                "total_orders": ":,",
                "total_revenue": ":,.0f",
                "avg_delivery_days": ":.1f",
                "late_delivery_pct": ":.2f",
                "avg_review_score": ":.2f",
                "state_lat": False,
                "state_lng": False,
            },
            color_continuous_scale="RdYlGn_r",
            title="Brazil State Revenue & Late Delivery Rate (%)",
        )
        fig_map.update_geos(
            scope="south america",
            showcountries=True,
            countrycolor="#CCCCCC",
            fitbounds="locations",
        )
        fig_map.update_layout(height=480, margin=dict(l=0, r=0, t=40, b=0))
        st.plotly_chart(fig_map, width="stretch")

    st.markdown("**State-Level Logistics & SLA Performance**")
    st.dataframe(
        state_df.drop(columns=["state_lat", "state_lng"]),
        width="stretch",
        hide_index=True,
    )

# --- TAB 5: WHAT-IF REVENUE SIMULATOR ---
with tab5:
    st.subheader("Interactive 'What-If' Revenue & Retention Simulator")

    # Use trailing 12 full months (Sep 2017 - Aug 2018) as the annualized baseline
    t12m_df = monthly_df.tail(12)
    annual_baseline_rev = float(t12m_df["total_revenue"].sum())
    annual_orders = int(t12m_df["total_orders"].sum())
    annual_aov = annual_baseline_rev / annual_orders
    annual_late_orders = int(t12m_df["late_orders"].sum())

    at_risk_row = rfm_df[rfm_df["customer_segment"] == "At-Risk VIPs"].iloc[0]
    at_risk_customers = int(at_risk_row["customers"])
    at_risk_ltv = float(at_risk_row["avg_ltv"])

    anchored_repeat_default = round(observed_repeat_rate_pct * 2.0) / 2.0

    st.info(
        "**Scenario Disclaimer:** Outputs below are illustrative scenario estimates based on your slider inputs, "
        "not predictive forecasts."
    )
    st.caption(
        f"Annualized Baseline (Sep 2017 – Aug 2018): **R$ {annual_baseline_rev:,.0f}** "
        f"across **{annual_orders:,}** delivered orders (AOV: **R$ {annual_aov:.2f}**, "
        f"Late Orders: **{annual_late_orders:,}**). Observed dataset repeat-customer rate: "
        f"**{observed_repeat_rate_pct:.2f}%** (slider defaults anchored to **{anchored_repeat_default:.1f}%**)."
    )

    s1, s2, s3, s4 = st.columns(4)
    winback_pct = s1.slider(
        "Win-Back Rate on At-Risk VIPs (%)",
        0.0,
        25.0,
        anchored_repeat_default,
        0.5,
    )
    late_reduction_pct = s2.slider("Reduce Late Deliveries by (%)", 0.0, 50.0, 15.0, 1.0)
    saved_repeat_pct = s3.slider(
        "Repeat Order Rate on Saved Late Orders (%)",
        0.0,
        30.0,
        anchored_repeat_default,
        0.5,
    )
    aov_lift_pct = s4.slider("Average Order Value Lift (%)", 0.0, 15.0, 2.0, 0.5)

    winback_revenue = at_risk_customers * (winback_pct / 100.0) * at_risk_ltv
    saved_late_orders = annual_late_orders * (late_reduction_pct / 100.0)
    logistics_retention_rev = saved_late_orders * (saved_repeat_pct / 100.0) * annual_aov
    aov_lift_rev = annual_baseline_rev * (aov_lift_pct / 100.0)
    total_projected_lift = winback_revenue + logistics_retention_rev + aov_lift_rev

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("VIP Win-Back Revenue", f"R$ {winback_revenue:,.0f}")
    m2.metric("Logistics Retention Gain", f"R$ {logistics_retention_rev:,.0f}")
    m3.metric("AOV Expansion Gain", f"R$ {aov_lift_rev:,.0f}")
    m4.metric(
        "Total Projected Scenario Lift",
        f"R$ {total_projected_lift:,.0f}",
        f"+{(total_projected_lift / annual_baseline_rev) * 100:.2f}% vs. T12M",
    )

    sim_df = pd.DataFrame(
        {
            "Lever": ["VIP Win-Back", "Logistics Retention", "AOV Expansion"],
            "Projected Revenue (R$)": [winback_revenue, logistics_retention_rev, aov_lift_rev],
        }
    )
    fig_sim = px.bar(
        sim_df,
        x="Lever",
        y="Projected Revenue (R$)",
        text_auto=",.0f",
        color="Lever",
        color_discrete_sequence=["#00B4D8", "#06D6A0", "#FFB703"],
        title="Breakdown of Illustrative Annual Scenario Impact",
    )
    fig_sim.update_layout(showlegend=False, height=380)
    st.plotly_chart(fig_sim, width="stretch")

    with st.expander("Model Assumptions & Formulas"):
        st.markdown(
            f"""
            - **Observed Repeat-Customer Baseline ({observed_repeat_rate_pct:.2f}%):** Only {observed_repeat_rate_pct:.2f}% of delivered Olist customers placed 2+ orders. Default win-back and repeat-conversion sliders are anchored to **{anchored_repeat_default:.1f}%** so baseline scenarios reflect historical repeat behavior rather than over-optimistic retention assumptions; slide higher to test upside cases.
            - **At-Risk VIPs Definition:** Customers in the top-two Monetary quintiles (`m_score >= 4`) and bottom-two Recency quintiles (`r_score <= 2`) — mostly high-spend one-time buyers inactive for 12+ months (`{at_risk_customers:,}` customers, historical Avg LTV `R$ {at_risk_ltv:,.2f}`).
            - **VIP Win-Back:** `{at_risk_customers:,}` At-Risk VIPs × Win-Back Rate × Historical Avg LTV (`R$ {at_risk_ltv:,.2f}`).
            - **Logistics Retention:** `{annual_late_orders:,}` trailing-12-month late orders × Late Reduction Rate × Repeat Order Rate × Annualized AOV (`R$ {annual_aov:.2f}`).
            - **AOV Expansion:** Trailing-12-month baseline revenue (`R$ {annual_baseline_rev:,.0f}`) × AOV Lift (%).
            """
        )
