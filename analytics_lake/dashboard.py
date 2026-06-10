"""Streamlit dashboard for the local analytics data lake.

Run:
  streamlit run analytics_lake/dashboard.py

Opens at http://localhost:8501 by default. Reads Parquet directly via DuckDB
(no separate database server). Connection + views are cached for the session.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import altair as alt
import duckdb
import pandas as pd
import streamlit as st

REPO_ROOT = Path(__file__).resolve().parents[2]
VIEWS_SQL = Path(__file__).with_name("views.sql")

st.set_page_config(page_title="Analytics Lake", layout="wide", page_icon=":bar_chart:")


@st.cache_resource
def get_conn():
    con = duckdb.connect(":memory:")
    con.execute("SET memory_limit='2GB'")
    con.execute(f"PRAGMA enable_progress_bar = false")
    # Resolve relative paths in views.sql against REPO_ROOT.
    sql = VIEWS_SQL.read_text().replace(
        "'data/analytics/", f"'{(REPO_ROOT / 'data' / 'analytics').as_posix()}/"
    )
    con.execute(sql)
    return con


@st.cache_data(ttl=300)
def q(sql: str, params: tuple | None = None) -> pd.DataFrame:
    con = get_conn()
    if params:
        return con.execute(sql, params).fetchdf()
    return con.execute(sql).fetchdf()


# ---------------- Sidebar nav ----------------
st.sidebar.title("Analytics Lake")
page = st.sidebar.radio(
    "View",
    ["Overview", "GSC top queries", "GSC site drill-down",
     "GA4 fleet", "GA4 property drill-down", "Access coverage"],
    label_visibility="collapsed",
)

st.sidebar.caption("Data lake reads from `data/analytics/` via DuckDB.")
st.sidebar.caption("Refresh: cache TTL is 5 min — click *Rerun* (`R`) to bust.")


# ---------------- Pages ----------------

def page_overview():
    st.title("Overview")

    # Top-line metrics
    gsc = q("""
        SELECT count(*) AS rows, count(DISTINCT host) AS hosts,
               min(date) AS earliest, max(date) AS latest,
               sum(clicks) AS clicks, sum(impressions) AS impressions
        FROM gsc_search_analytics
    """).iloc[0]
    ga4 = q("""
        SELECT count(*) AS rows, count(DISTINCT property_id) AS props,
               min(date) AS earliest, max(date) AS latest,
               sum(sessions) AS sessions, sum(total_users) AS users
        FROM ga4_property_metrics
    """).iloc[0]
    meta = q("""
        SELECT
          (SELECT count(DISTINCT host) FROM meta_sites) AS gsc_sites_known,
          (SELECT count(DISTINCT property_id) FROM meta_properties) AS ga4_properties_known,
          (SELECT count(*) FROM meta_token_health WHERE status='ok') AS tokens_ok,
          (SELECT count(*) FROM meta_token_health WHERE status='dead_token') AS tokens_dead
    """).iloc[0]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("GSC rows", f"{int(gsc['rows']):,}", f"{int(gsc['hosts'])} hosts")
    c2.metric("GA4 daily rows", f"{int(ga4['rows']):,}", f"{int(ga4['props'])} properties")
    c3.metric("GSC clicks", f"{int(gsc['clicks']):,}", f"{int(gsc['impressions']):,} impr")
    c4.metric("GA4 sessions", f"{int(ga4['sessions']):,}", f"{int(ga4['users']):,} users")

    st.markdown("---")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("GSC sites known", int(meta["gsc_sites_known"]))
    c2.metric("GA4 properties known", int(meta["ga4_properties_known"]))
    c3.metric("Live tokens", int(meta["tokens_ok"]))
    c4.metric("Dead tokens", int(meta["tokens_dead"]), delta_color="inverse")

    st.markdown("---")
    st.subheader("Date coverage")
    c1, c2 = st.columns(2)
    c1.write(f"**GSC:** {gsc['earliest']} -> {gsc['latest']}")
    c2.write(f"**GA4:** {ga4['earliest']} -> {ga4['latest']}")

    st.subheader("GA4 fleet daily (last 28 days)")
    df = q("""
        SELECT date, sum(sessions) AS sessions, sum(total_users) AS users,
               sum(screen_page_views) AS page_views
        FROM ga4_property_metrics
        WHERE date >= current_date - INTERVAL 28 DAY
        GROUP BY date ORDER BY date
    """)
    chart = alt.Chart(df).transform_fold(
        ["sessions", "users", "page_views"], as_=["metric", "value"]
    ).mark_line(point=True).encode(
        x="date:T", y=alt.Y("value:Q", title="value"),
        color="metric:N", tooltip=["date:T", "metric:N", "value:Q"],
    ).properties(height=280)
    st.altair_chart(chart, use_container_width=True)

    st.subheader("GSC fleet daily clicks (last 28 days)")
    df = q("""
        SELECT date, sum(clicks) AS clicks, sum(impressions) AS impressions
        FROM gsc_search_analytics
        WHERE date >= current_date - INTERVAL 28 DAY
        GROUP BY date ORDER BY date
    """)
    chart = alt.Chart(df).transform_fold(
        ["clicks", "impressions"], as_=["metric", "value"]
    ).mark_line(point=True).encode(
        x="date:T", y=alt.Y("value:Q", title="value", scale=alt.Scale(type="log")),
        color="metric:N", tooltip=["date:T", "metric:N", "value:Q"],
    ).properties(height=280)
    st.altair_chart(chart, use_container_width=True)


def page_gsc_top_queries():
    st.title("GSC top queries (fleet-wide)")
    days = st.slider("Window (days)", 7, 90, 28, 7)
    min_clicks = st.slider("Min clicks", 0, 1000, 5, 5)

    df = q(f"""
        SELECT query,
               sum(clicks) AS clicks,
               sum(impressions) AS impressions,
               CASE WHEN sum(impressions)=0 THEN 0
                    ELSE sum(clicks)::DOUBLE / sum(impressions) END AS ctr,
               count(DISTINCT host) AS sites,
               avg(position) AS avg_position
        FROM gsc_search_analytics
        WHERE date >= current_date - INTERVAL {days} DAY
          AND query <> '' AND query IS NOT NULL
        GROUP BY query
        HAVING sum(clicks) >= {min_clicks}
        ORDER BY clicks DESC
        LIMIT 500
    """)
    st.caption(f"Showing {len(df):,} queries with clicks >= {min_clicks} over last {days} days.")
    st.dataframe(df, use_container_width=True, height=600)


def page_gsc_site_drilldown():
    st.title("GSC site drill-down")
    hosts = q("""
        SELECT host, sum(clicks) AS clicks
        FROM gsc_search_analytics
        WHERE date >= current_date - INTERVAL 28 DAY
        GROUP BY host ORDER BY clicks DESC
    """)["host"].tolist()
    if not hosts:
        st.warning("No GSC data in the lake yet.")
        return
    host = st.selectbox("Host", hosts, index=0)

    days = st.slider("Window (days)", 7, 90, 28, 7)

    # Daily totals chart
    df_daily = q(f"""
        SELECT date, sum(clicks) AS clicks, sum(impressions) AS impressions,
               avg(position) AS avg_position
        FROM gsc_search_analytics
        WHERE host = ? AND date >= current_date - INTERVAL {days} DAY
        GROUP BY date ORDER BY date
    """, (host,))
    if df_daily.empty:
        st.warning(f"No data for {host} in the last {days} days.")
        return

    st.subheader(f"Daily clicks & impressions — {host}")
    fold = alt.Chart(df_daily).transform_fold(
        ["clicks", "impressions"], as_=["metric", "value"]
    ).mark_line(point=True).encode(
        x="date:T", y=alt.Y("value:Q", scale=alt.Scale(type="log")),
        color="metric:N", tooltip=["date:T", "metric:N", "value:Q"]
    ).properties(height=240)
    st.altair_chart(fold, use_container_width=True)

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Top queries")
        st.dataframe(q(f"""
            SELECT query, sum(clicks) AS clicks, sum(impressions) AS impr,
                   avg(position) AS avg_pos
            FROM gsc_search_analytics
            WHERE host = ? AND date >= current_date - INTERVAL {days} DAY
              AND query <> ''
            GROUP BY query ORDER BY clicks DESC LIMIT 100
        """, (host,)), use_container_width=True, height=400)
    with c2:
        st.subheader("Top pages")
        st.dataframe(q(f"""
            SELECT page, sum(clicks) AS clicks, sum(impressions) AS impr,
                   avg(position) AS avg_pos
            FROM gsc_search_analytics
            WHERE host = ? AND date >= current_date - INTERVAL {days} DAY
              AND page <> ''
            GROUP BY page ORDER BY clicks DESC LIMIT 100
        """, (host,)), use_container_width=True, height=400)


def page_ga4_fleet():
    st.title("GA4 fleet view")
    days = st.slider("Window (days)", 7, 90, 28, 7)

    st.subheader("Daily totals")
    df = q(f"""
        SELECT date,
               count(DISTINCT property_id) AS properties,
               sum(sessions) AS sessions,
               sum(total_users) AS users,
               sum(screen_page_views) AS page_views,
               sum(conversions) AS conversions
        FROM ga4_property_metrics
        WHERE date >= current_date - INTERVAL {days} DAY
        GROUP BY date ORDER BY date
    """)
    st.dataframe(df, use_container_width=True)

    st.subheader("Top traffic sources fleet-wide")
    df = q(f"""
        SELECT session_source, session_medium, session_default_channel_group,
               sum(sessions) AS sessions, sum(active_users) AS users,
               count(DISTINCT property_id) AS properties
        FROM ga4_traffic_sources
        WHERE date >= current_date - INTERVAL {days} DAY
        GROUP BY 1,2,3 ORDER BY sessions DESC LIMIT 100
    """)
    st.dataframe(df, use_container_width=True, height=400)


def page_ga4_property_drilldown():
    st.title("GA4 property drill-down")
    props = q("""
        SELECT p.property_id, p.property_name, sum(m.sessions) AS sessions
        FROM ga4_property_metrics m
        LEFT JOIN meta_properties p USING (property_id)
        WHERE m.date >= current_date - INTERVAL 28 DAY
        GROUP BY p.property_id, p.property_name
        ORDER BY sessions DESC
    """)
    if props.empty:
        st.warning("No GA4 data in the lake yet.")
        return
    props["label"] = props.apply(
        lambda r: f"{r['property_name'] or '(unnamed)'}  [{r['property_id']}]  {int(r['sessions'] or 0):,} sess", axis=1
    )
    label = st.selectbox("Property", props["label"].tolist())
    pid = props.loc[props["label"] == label, "property_id"].iloc[0]

    days = st.slider("Window (days)", 7, 90, 28, 7)

    st.subheader("Daily metrics")
    df = q(f"""
        SELECT date, sessions, total_users, screen_page_views,
               conversions, engagement_rate
        FROM ga4_property_metrics
        WHERE property_id = ? AND date >= current_date - INTERVAL {days} DAY
        ORDER BY date
    """, (pid,))
    if df.empty:
        st.warning(f"No data for property {pid} in the window.")
        return

    chart = alt.Chart(df).transform_fold(
        ["sessions", "total_users", "screen_page_views"], as_=["metric", "value"]
    ).mark_line(point=True).encode(
        x="date:T", y="value:Q", color="metric:N",
        tooltip=["date:T", "metric:N", "value:Q"],
    ).properties(height=240)
    st.altair_chart(chart, use_container_width=True)

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Traffic sources")
        st.dataframe(q(f"""
            SELECT session_source, session_medium, session_default_channel_group,
                   sum(sessions) AS sessions, sum(active_users) AS users
            FROM ga4_traffic_sources
            WHERE property_id = ? AND date >= current_date - INTERVAL {days} DAY
            GROUP BY 1,2,3 ORDER BY sessions DESC LIMIT 50
        """, (pid,)), use_container_width=True, height=400)
    with c2:
        st.subheader("Top pages")
        st.dataframe(q(f"""
            SELECT page_path, sum(screen_page_views) AS views,
                   sum(active_users) AS users
            FROM ga4_top_pages
            WHERE property_id = ? AND date >= current_date - INTERVAL {days} DAY
            GROUP BY page_path ORDER BY views DESC LIMIT 50
        """, (pid,)), use_container_width=True, height=400)


def page_access_coverage():
    st.title("Access coverage")

    st.subheader("Token health")
    st.dataframe(q("SELECT * FROM meta_token_health"), use_container_width=True)

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("GSC sites by token")
        st.dataframe(q("""
            SELECT account, count(*) AS sites
            FROM meta_sites GROUP BY account ORDER BY sites DESC
        """), use_container_width=True)
        st.subheader("Unique GSC hosts")
        st.metric("count", int(q("SELECT count(DISTINCT host) AS c FROM meta_sites").iloc[0]["c"]))
    with c2:
        st.subheader("GA4 properties by token")
        st.dataframe(q("""
            SELECT account, count(*) AS properties
            FROM meta_properties GROUP BY account ORDER BY properties DESC
        """), use_container_width=True)
        st.subheader("Unique GA4 properties")
        st.metric("count", int(q("SELECT count(DISTINCT property_id) AS c FROM meta_properties").iloc[0]["c"]))


PAGES = {
    "Overview": page_overview,
    "GSC top queries": page_gsc_top_queries,
    "GSC site drill-down": page_gsc_site_drilldown,
    "GA4 fleet": page_ga4_fleet,
    "GA4 property drill-down": page_ga4_property_drilldown,
    "Access coverage": page_access_coverage,
}

PAGES[page]()
