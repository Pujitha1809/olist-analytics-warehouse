from pathlib import Path
import duckdb
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(
    page_title="Olist E-Commerce Analytics & Churn Simulator",
    page_icon="📊",
    layout="wide",
)

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "olist_warehouse.duckdb"


@st.cache_data
def load_marts():
    con = duckdb.connect(str(DB_PATH), read_only=True)
    monthly = con.execute("SELECT * FROM analytics.mart_monthly_kpis").df()
    cohorts = con.execute("SELECT * FROM analytics.mart_cohort_retention").df()
    rfm = con.execute("""
        SELECT
            customer_segment,
            COUNT(*) AS customers,
            ROUND(SUM(monetary), 2) AS total_revenue,
            ROUND(AVG(monetary), 2) AS avg_ltv,
            ROUND(AVG(recency_days), 1) AS avg_recency
        FROM analytics.mart_rfm_segments
        GROUP BY customer_segment
        ORDER BY total_revenue DESC
    """).df()
    delivery = con.execute("SELECT * FROM analytics.mart_delivery_impact").df()
    con.close()
    return monthly, cohorts, rfm, delivery


monthly_df, cohort_df, rfm_df, delivery_df = load_marts()

st.title("Olist E-Commerce Data Warehouse & Revenue Simulator")
st.caption("DuckDB Star Schema (9 Tables) • SQL Window Functions • RFM Segmentation • What-If Modeling")

# Top KPI Row
total_rev = monthly_df["total_revenue"].sum()
total_orders = int(monthly_df["total_orders"].sum())
avg_aov = total_rev / total_orders
avg_late = monthly_df["late_delivery_pct"].mean()
avg_rating = monthly_df["avg_review_score"].mean()

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Total Revenue (2017–18)", f"R$ {total_rev/1e6:.2f}M")
c2.metric("Delivered Orders", f"{total_orders:,}")
c3.metric("Avg Order Value", f"R$ {avg_aov:.2f}")
c4.metric("Avg Late Delivery Rate", f"{avg_late:.2f}%")
c5.metric("Avg Review Score", f"{avg_rating:.2f} / 5.0")

tab1, tab2, tab3, tab4 = st.tabs([
    "📈 Executive Overview",
    "🔥 Cohort Retention",
    "🎯 RFM & Delivery Impact",
    "🧮 What-If Revenue Simulator",
])

# --- TAB 1: EXECUTIVE OVERVIEW ---
with tab1:
    col1, col2 = st.columns([2, 1])
    with col1:
        fig_rev = go.Figure()
        fig_rev.add_trace(go.Bar(
            x=monthly_df["purchase_month"],
            y=monthly_df["total_revenue"],
            name="Revenue (R$)",
            marker_color="#00B4D8",
        ))
        fig_rev.add_trace(go.Scatter(
            x=monthly_df["purchase_month"],
            y=monthly_df["mom_revenue_growth_pct"],
            name="MoM Growth (%)",
            yaxis="y2",
            line=dict(color="#FFB703", width=2.5),
        ))
        fig_rev.update_layout(
            title="Monthly Revenue & MoM Growth (%)",
            yaxis=dict(title="Revenue (R$)"),
            yaxis2=dict(title="MoM Growth (%)", overlaying="y", side="right"),
            legend=dict(orientation="h", y=1.12),
            height=420,
        )
        st.plotly_chart(fig_rev, width="stretch")

    with col2:
        fig_late = px.line(
            monthly_df,
            x="purchase_month",
            y="late_delivery_pct",
            markers=True,
            title="Monthly Late Delivery Rate (%)",
            color_discrete_sequence=["#EF476F"],
        )
        fig_late.update_layout(height=420, yaxis_title="Late Orders (%)")
        st.plotly_chart(fig_late, use_container_width=True)

# --- TAB 2: COHORT RETENTION ---
with tab2:
    st.subheader("Monthly Customer Cohort Retention Matrix (%)")
    cohort_filtered = cohort_df[cohort_df["month_number"] <= 12].copy()
    cohort_filtered["cohort_label"] = pd.to_datetime(cohort_filtered["cohort_month"]).dt.strftime("%Y-%m")
    pivot = cohort_filtered.pivot(index="cohort_label", columns="month_number", values="retention_rate_pct")

    fig_cohort = px.imshow(
        pivot,
        text_auto=".2f",
        color_continuous_scale="Teal",
        aspect="auto",
        labels=dict(x="Months Since First Purchase", y="Cohort Month", color="Retention %"),
    )
    fig_cohort.update_layout(height=520)
    st.plotly_chart(fig_cohort, use_container_width=True)
    st.info(
        "**Business Insight:** Month-1 repeat purchase rates hover below 1%, showing Olist operates "
        "primarily as a one-time acquisition marketplace. Even a 2–3% lift in repeat purchases via "
        "post-delivery retention campaigns represents a massive revenue lever."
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
        )
        fig_rfm.update_layout(height=420, xaxis_title="Segment", yaxis_title="Total Revenue (R$)")
        st.plotly_chart(fig_rfm, use_container_width=True)

    with col2:
        fig_del = go.Figure()
        fig_del.add_trace(go.Bar(
            x=delivery_df["delivery_bucket"],
            y=delivery_df["low_rating_pct"],
            name="Low Rating % (1–2 Stars)",
            marker_color="#EF476F",
        ))
        fig_del.add_trace(go.Scatter(
            x=delivery_df["delivery_bucket"],
            y=delivery_df["avg_review_score"],
            name="Avg Review Score",
            yaxis="y2",
            line=dict(color="#06D6A0", width=3),
            mode="lines+markers",
        ))
        fig_del.update_layout(
            title="Delivery Delay vs. Customer Satisfaction",
            yaxis=dict(title="Low Rating (%)"),
            yaxis2=dict(title="Avg Score (1–5)", overlaying="y", side="right", range=[0, 5.2]),
            legend=dict(orientation="h", y=1.12),
            height=420,
        )
        st.plotly_chart(fig_del, use_container_width=True)

    st.dataframe(rfm_df, use_container_width=True, hide_index=True)

# --- TAB 4: WHAT-IF REVENUE SIMULATOR ---
with tab4:
    st.subheader("Interactive 'What-If' Revenue & Retention Simulator")
    st.write("Adjust operational levers below to project incremental annual revenue impact:")

    at_risk_row = rfm_df[rfm_df["customer_segment"] == "At-Risk VIPs"].iloc[0]
    at_risk_customers = int(at_risk_row["customers"])
    at_risk_ltv = float(at_risk_row["avg_ltv"])

    late_orders = int(delivery_df[delivery_df["delivery_bucket"].str.contains("Late")]["total_orders"].sum())

    s1, s2, s3 = st.columns(3)
    winback_pct = s1.slider("Win-Back Rate on At-Risk VIPs (%)", 0.0, 25.0, 5.0, 0.5)
    late_reduction_pct = s2.slider("Reduce Late Deliveries by (%)", 0.0, 50.0, 15.0, 1.0)
    aov_lift_pct = s3.slider("Average Order Value Lift (%)", 0.0, 15.0, 2.0, 0.5)

    # Financial projections
    winback_revenue = at_risk_customers * (winback_pct / 100.0) * at_risk_ltv
    # Assume 15% of saved late-delivery customers place 1 extra repeat order at avg AOV
    saved_late_orders = late_orders * (late_reduction_pct / 100.0)
    logistics_retention_rev = saved_late_orders * 0.15 * avg_aov
    aov_lift_rev = total_rev * (aov_lift_pct / 100.0)
    total_projected_lift = winback_revenue + logistics_retention_rev + aov_lift_rev

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("VIP Win-Back Revenue", f"R$ {winback_revenue:,.0f}")
    m2.metric("Logistics Retention Gain", f"R$ {logistics_retention_rev:,.0f}")
    m3.metric("AOV Expansion Gain", f"R$ {aov_lift_rev:,.0f}")
    m4.metric("Total Projected Lift", f"R$ {total_projected_lift:,.0f}", f"+{(total_projected_lift/total_rev)*100:.2f}%")

    sim_df = pd.DataFrame({
        "Lever": ["VIP Win-Back", "Logistics Retention", "AOV Expansion"],
        "Projected Revenue (R$)": [winback_revenue, logistics_retention_rev, aov_lift_rev],
    })
    fig_sim = px.bar(
        sim_df,
        x="Lever",
        y="Projected Revenue (R$)",
        text_auto=",.0f",
        color="Lever",
        color_discrete_sequence=["#00B4D8", "#06D6A0", "#FFB703"],
        title="Breakdown of Projected Revenue Impact",
    )
    st.plotly_chart(fig_sim, use_container_width=True)