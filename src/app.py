import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from agents.orchestrator import run_orchestrator
from agents.risk_agent import (
    yield_curve_analysis,
    credit_spread_analysis,
    duration_risk_analysis,
    concentration_risk,
    stress_test,
)
from utils.sql_runner import run_query, tbl
from utils.formatters import (
    format_currency,
    format_bps,
    format_pct,
    format_millions,
    agent_response_to_markdown,
)

# ---------------------------------------------------------------------------
# Page config & styling
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Bond Portfolio Intelligence",
    page_icon=None,
    layout="wide",
    initial_sidebar_state="collapsed",
)

# Professional monochromatic blue palette for charts
BLUE_PALETTE = [
    "#1e3a5f", "#2563eb", "#3b82f6", "#60a5fa",
    "#93c5fd", "#1d4ed8", "#1e40af", "#2d5fa0",
    "#4b7bc4", "#6b9fd4",
]
ACCENT = "#2563eb"
ACCENT_MUTED = "#3b82f6"
NEG_COLOR = "#dc2626"
POS_COLOR = "#16a34a"
TMPL = "plotly_white"

st.markdown("""
<style>
/* Page background */
[data-testid="stAppViewContainer"] {
    background: #ffffff;
}
[data-testid="stHeader"] {
    background: transparent;
}

/* Remove default Streamlit padding */
.block-container {
    padding-top: 1.5rem;
    padding-bottom: 2rem;
}

/* App header */
.app-header {
    border-bottom: 1px solid #e2e8f0;
    padding-bottom: 0.75rem;
    margin-bottom: 0.25rem;
}
.app-title {
    font-size: 1.25rem;
    font-weight: 600;
    color: #0f172a;
    letter-spacing: -0.01em;
    margin: 0;
}
.app-subtitle {
    font-size: 0.75rem;
    color: #94a3b8;
    margin-top: 0.25rem;
}

/* KPI cards */
.kpi-row {
    display: flex;
    gap: 1px;
    background: #e2e8f0;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    overflow: hidden;
    margin-bottom: 1.25rem;
}
.kpi-card {
    background: #ffffff;
    padding: 14px 18px;
    flex: 1;
}
.kpi-label {
    font-size: 0.7rem;
    font-weight: 500;
    color: #94a3b8;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    margin-bottom: 4px;
}
.kpi-value {
    font-size: 1.35rem;
    font-weight: 600;
    color: #0f172a;
    line-height: 1;
}

/* Section headings */
.section-title {
    font-size: 0.8rem;
    font-weight: 600;
    color: #475569;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    margin: 1rem 0 0.5rem 0;
    padding-bottom: 0.4rem;
    border-bottom: 1px solid #f1f5f9;
}

/* Tab styling */
[data-testid="stTabs"] [data-testid="stTab"] {
    font-size: 0.8rem;
    font-weight: 500;
    color: #64748b;
}
[data-testid="stTabs"] [data-testid="stTab"][aria-selected="true"] {
    color: #0f172a;
    font-weight: 600;
}

/* Chat sample buttons */
.stButton > button {
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    color: #334155;
    font-size: 0.8rem;
    border-radius: 6px;
    padding: 0.5rem 0.75rem;
    font-weight: 400;
}
.stButton > button:hover {
    background: #f1f5f9;
    border-color: #cbd5e1;
    color: #0f172a;
}

/* Inline chat form — borderless, same height as native chat_input */
div[data-testid="stForm"] {
    border: none !important;
    padding: 0 !important;
}
div[data-testid="stForm"] input[type="text"] {
    height: 2.75rem !important;
    border-radius: 8px !important;
    border: 1px solid #e2e8f0 !important;
    font-size: 0.875rem !important;
    padding: 0.6rem 0.9rem !important;
    background: #f8fafc !important;
    box-sizing: border-box !important;
}
div[data-testid="stForm"] input[type="text"]:focus {
    border-color: #2563eb !important;
    box-shadow: none !important;
    background: #fff !important;
}
div[data-testid="stForm"] .stFormSubmitButton button {
    height: 2.75rem !important;
    width: 2.75rem !important;
    border-radius: 8px !important;
    border: none !important;
    background: #2563eb !important;
    color: white !important;
    font-size: 1.1rem !important;
    padding: 0 !important;
    box-sizing: border-box !important;
}
div[data-testid="stForm"] .stFormSubmitButton button:hover {
    background: #1d4ed8 !important;
}

/* Dataframe table */
[data-testid="stDataFrame"] {
    border: 1px solid #e2e8f0;
    border-radius: 6px;
}

/* Metric override */
[data-testid="stMetric"] label {
    font-size: 0.75rem;
    color: #64748b;
    font-weight: 500;
}
[data-testid="stMetricValue"] {
    font-size: 1.5rem;
    font-weight: 600;
    color: #0f172a;
}
</style>
""", unsafe_allow_html=True)


def _chart_layout(fig, title="", height=320):
    fig.update_layout(
        title=dict(text=title, font=dict(size=13, color="#334155"), x=0, xanchor="left"),
        paper_bgcolor="white",
        plot_bgcolor="white",
        font=dict(family="Inter, -apple-system, sans-serif", size=11, color="#475569"),
        margin=dict(t=40 if title else 16, b=24, l=8, r=8),
        height=height,
        legend=dict(
            orientation="h", yanchor="bottom", y=1.02,
            xanchor="left", x=0,
            font=dict(size=10),
        ),
        xaxis=dict(
            showgrid=False, zeroline=False,
            tickfont=dict(size=10), linecolor="#e2e8f0",
        ),
        yaxis=dict(
            showgrid=True, gridcolor="#f1f5f9",
            zeroline=False, tickfont=dict(size=10),
        ),
    )
    return fig


# ---------------------------------------------------------------------------
# Cached data loaders
# ---------------------------------------------------------------------------

@st.cache_data(ttl=300)
def fetch_portfolio_overview():
    sql = f"""
    SELECT
        b.sector,
        b.region,
        h.ibbgid,
        b.issuer_name,
        b.cusip_cins,
        h.holding_market_value,
        h.benchmark_weight,
        h.active_weight,
        p.ytm,
        p.oas,
        p.mod_duration
    FROM {tbl('fact_portfolio_holdings')} h
    JOIN {tbl('dim_bond')} b                ON h.ibbgid = b.ibbgid AND b.is_current = TRUE
    JOIN {tbl('fact_bond_daily_prices')} p  ON h.ibbgid = p.ibbgid AND h.pricing_date = p.pricing_date
    WHERE h.pricing_date = (
        SELECT MAX(pricing_date) FROM {tbl('fact_portfolio_holdings')}
    )
    ORDER BY h.holding_market_value DESC
    """
    return run_query(sql)


@st.cache_data(ttl=300)
def fetch_yield_curve():
    return yield_curve_analysis()


@st.cache_data(ttl=300)
def fetch_credit_spread():
    return credit_spread_analysis()


@st.cache_data(ttl=300)
def fetch_duration_risk():
    return duration_risk_analysis()


@st.cache_data(ttl=300)
def fetch_concentration():
    return concentration_risk()


@st.cache_data(ttl=300)
def fetch_stress(shock: int):
    return stress_test(rate_shock_bps=shock)


# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------

st.markdown(
    '<div class="app-header">'
    '<div class="app-title">Bond Portfolio Intelligence</div>'
    '<div class="app-subtitle">AI-powered analytics for fixed income portfolios</div>'
    '</div>',
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------------------
# Tabs
# ---------------------------------------------------------------------------

tab_chat, tab_portfolio, tab_yield, tab_risk = st.tabs([
    "Chat",
    "Portfolio",
    "Yield Analysis",
    "Risk",
])

# ===========================================================================
# TAB 1 — CHAT
# ===========================================================================

with tab_chat:
    if "messages" not in st.session_state:
        st.session_state.messages = []

    prompt = None

    # ── EMPTY STATE: inline input sits right below the suggested questions ──
    if not st.session_state.messages:
        direct = st.session_state.pop("_direct_prompt", None)
        if direct:
            prompt = direct
        else:
            st.markdown('<div class="section-title">Portfolio Assistant</div>', unsafe_allow_html=True)
            st.caption("Ask a question or choose a sample below.")

            col1, col2, col3 = st.columns(3)
            samples = [
                "What are the top 10 holdings by weight?",
                "Show the yield curve shape for our portfolio",
                "Which sectors have the highest credit spreads?",
            ]
            for col, q in zip([col1, col2, col3], samples):
                if col.button(q, use_container_width=True):
                    st.session_state._direct_prompt = q
                    st.rerun()

            st.markdown("<div style='height:0.5rem'></div>", unsafe_allow_html=True)

            # Inline input — appears immediately below the sample buttons
            with st.form("chat_form_empty", clear_on_submit=True):
                inp_col, btn_col = st.columns([11, 1], vertical_alignment="bottom")
                user_input = inp_col.text_input(
                    "", placeholder="Ask about your bond portfolio...",
                    label_visibility="collapsed",
                )
                sent = btn_col.form_submit_button("↑")
            if sent and user_input:
                prompt = user_input

    # ── CONVERSATION STATE: scrollable history + chat_input pinned to bottom ──
    else:
        st.session_state.pop("_direct_prompt", None)

        chat_container = st.container(height=520, border=False)
        with chat_container:
            for msg in st.session_state.messages:
                with st.chat_message(msg["role"]):
                    st.markdown(msg["content"])

        prompt = st.chat_input("Ask about your bond portfolio...")

        if st.button("Clear conversation", type="secondary"):
            st.session_state.messages = []
            st.rerun()

    # ── PROCESS PROMPT (same path for both states) ──
    if prompt:
        st.session_state.messages.append({"role": "user", "content": prompt})

        render_in = locals().get("chat_container") or st.container()
        with render_in:
            with st.chat_message("user"):
                st.markdown(prompt)

            with st.chat_message("assistant"):
                with st.spinner("Analyzing..."):
                    history = [
                        m for m in st.session_state.messages[:-1]
                        if m["role"] in ("user", "assistant")
                    ]
                    result = run_orchestrator(prompt, chat_history=history)

                answer_md = agent_response_to_markdown(result)
                st.markdown(answer_md)

                if result.get("sources"):
                    unique_sources = list(dict.fromkeys(result["sources"]))
                    st.caption(f"Sources: {', '.join(unique_sources)}")

                for tr in result.get("tool_results", []):
                    if tr["tool"] == "call_genie_agent":
                        rows = tr["result"].get("results")
                        sql_used = tr["result"].get("sql")
                        if rows:
                            with st.expander("Data table", expanded=False):
                                st.dataframe(pd.DataFrame(rows), use_container_width=True)
                        if sql_used:
                            with st.expander("SQL", expanded=False):
                                st.code(sql_used, language="sql")

        st.session_state.messages.append({"role": "assistant", "content": answer_md})
        st.rerun()

# ===========================================================================
# TAB 2 — PORTFOLIO OVERVIEW
# ===========================================================================

with tab_portfolio:
    df_port, err_port = fetch_portfolio_overview()

    if err_port:
        st.error(f"Failed to load portfolio data: {err_port}")
        st.stop()

    total_mv = df_port["holding_market_value"].sum()
    num_bonds = df_port["ibbgid"].nunique()
    wtd_yield = (
        (df_port["ytm"] * df_port["holding_market_value"]).sum() / total_mv
        if total_mv > 0 else 0
    )
    wtd_duration = (
        (df_port["mod_duration"] * df_port["holding_market_value"]).sum() / total_mv
        if total_mv > 0 else 0
    )
    wtd_oas = (
        (df_port["oas"] * df_port["holding_market_value"]).sum() / total_mv
        if total_mv > 0 else 0
    )
    num_sectors = df_port["sector"].nunique()

    kpis = [
        ("Market Value", format_millions(total_mv)),
        ("Bonds", str(num_bonds)),
        ("Wtd Avg Yield", format_pct(wtd_yield)),
        ("Wtd Avg Duration", f"{wtd_duration:.1f}y"),
        ("Wtd Avg OAS", format_bps(wtd_oas)),
        ("Sectors", str(num_sectors)),
    ]
    cards_html = "".join(
        f'<div class="kpi-card"><div class="kpi-label">{lbl}</div>'
        f'<div class="kpi-value">{val}</div></div>'
        for lbl, val in kpis
    )
    st.markdown(f'<div class="kpi-row">{cards_html}</div>', unsafe_allow_html=True)

    c1, c2 = st.columns(2)

    with c1:
        sector_mv = (
            df_port.groupby("sector")["holding_market_value"]
            .sum()
            .reset_index()
            .sort_values("holding_market_value", ascending=False)
        )
        fig_sector = go.Figure(go.Pie(
            labels=sector_mv["sector"],
            values=sector_mv["holding_market_value"],
            hole=0.45,
            marker=dict(colors=BLUE_PALETTE, line=dict(color="white", width=1.5)),
            textinfo="none",
            hovertemplate="<b>%{label}</b><br>%{percent}<br>$%{value:,.0f}<extra></extra>",
        ))
        fig_sector.update_layout(
            title=dict(text="Sector Allocation", font=dict(size=13, color="#334155"), x=0),
            paper_bgcolor="white",
            font=dict(size=10, color="#475569"),
            margin=dict(t=40, b=0, l=0, r=0),
            height=300,
            legend=dict(
                orientation="v", yanchor="middle", y=0.5,
                xanchor="left", x=1.02, font=dict(size=9),
            ),
            showlegend=True,
        )
        st.plotly_chart(fig_sector, use_container_width=True)

    with c2:
        region_mv = (
            df_port.groupby("region")["holding_market_value"]
            .sum()
            .reset_index()
            .sort_values("holding_market_value", ascending=False)
        )
        fig_region = go.Figure(go.Bar(
            x=region_mv["region"],
            y=region_mv["holding_market_value"],
            marker_color=ACCENT,
            marker_line_width=0,
        ))
        _chart_layout(fig_region, title="Market Value by Region", height=300)
        fig_region.update_layout(
            yaxis_title="Market Value ($)",
            xaxis_title="",
        )
        st.plotly_chart(fig_region, use_container_width=True)

    st.markdown('<div class="section-title">Top 20 Holdings</div>', unsafe_allow_html=True)
    top20 = df_port.head(20)[
        ["ibbgid", "cusip_cins", "issuer_name", "sector",
         "holding_market_value", "benchmark_weight", "active_weight", "ytm", "oas", "mod_duration"]
    ].copy()
    top20["holding_market_value"] = top20["holding_market_value"].apply(lambda x: f"${x:,.0f}")
    top20["benchmark_weight"] = top20["benchmark_weight"].apply(lambda x: f"{x:.4f}%")
    top20["active_weight"] = top20["active_weight"].apply(lambda x: f"{x:.4f}%")
    top20["ytm"] = top20["ytm"].apply(lambda x: f"{x:.2f}%")
    top20["oas"] = top20["oas"].apply(lambda x: f"{x:.0f} bps")
    top20["mod_duration"] = top20["mod_duration"].apply(lambda x: f"{x:.1f}y")
    top20.columns = [
        "IBBGID", "CUSIP/CINS", "Issuer", "Sector",
        "Market Value", "Benchmark Wt", "Active Wt", "YTM", "OAS", "Duration",
    ]
    st.dataframe(top20, use_container_width=True, hide_index=True)

# ===========================================================================
# TAB 3 — YIELD ANALYSIS
# ===========================================================================

with tab_yield:
    yc = fetch_yield_curve()
    cs = fetch_credit_spread()

    if yc["error"]:
        st.error(f"Yield curve error: {yc['error']}")
    elif yc["data"] is not None and not yc["data"].empty:
        df_yc = yc["data"]

        fig_yc = make_subplots(specs=[[{"secondary_y": True}]])
        fig_yc.add_trace(
            go.Bar(
                x=df_yc["maturity_bucket"], y=df_yc["avg_oas_bps"],
                name="Avg OAS (bps)",
                marker_color="#93c5fd",
                marker_line_width=0,
            ),
            secondary_y=False,
        )
        fig_yc.add_trace(
            go.Scatter(
                x=df_yc["maturity_bucket"], y=df_yc["avg_ytm"],
                name="Avg YTM (%)",
                mode="lines+markers",
                line=dict(color=ACCENT, width=2),
                marker=dict(size=6, color=ACCENT),
            ),
            secondary_y=True,
        )
        fig_yc.update_layout(
            title=dict(text="Yield Curve — Avg YTM & OAS by Maturity Bucket", font=dict(size=13, color="#334155"), x=0),
            paper_bgcolor="white",
            plot_bgcolor="white",
            font=dict(size=11, color="#475569"),
            margin=dict(t=44, b=56, l=8, r=8),
            height=340,
            legend=dict(orientation="h", yanchor="top", y=-0.18, xanchor="left", x=0, font=dict(size=10), entrywidth=140, entrywidthmode="pixels"),
            xaxis=dict(showgrid=False, tickfont=dict(size=10)),
            yaxis=dict(showgrid=True, gridcolor="#f1f5f9", tickfont=dict(size=10), zeroline=False),
        )
        fig_yc.update_yaxes(title_text="OAS (bps)", title_font=dict(size=10), secondary_y=False)
        fig_yc.update_yaxes(title_text="YTM (%)", title_font=dict(size=10), secondary_y=True)
        st.plotly_chart(fig_yc, use_container_width=True)

        fig_dur = go.Figure(go.Bar(
            x=df_yc["maturity_bucket"],
            y=df_yc["avg_duration"],
            marker_color=ACCENT,
            marker_line_width=0,
            text=df_yc["avg_duration"].apply(lambda x: f"{x:.1f}y"),
            textposition="outside",
            textfont=dict(size=10),
        ))
        _chart_layout(fig_dur, title="Avg Modified Duration by Maturity Bucket", height=280)
        fig_dur.update_layout(yaxis_title="Duration (years)")
        st.plotly_chart(fig_dur, use_container_width=True)
    else:
        st.info("No yield curve data available.")

    if cs["error"]:
        st.error(f"Credit spread error: {cs['error']}")
    elif cs["data"] is not None and not cs["data"].empty:
        df_cs = cs["data"].sort_values("avg_oas_bps", ascending=True)
        st.markdown('<div class="section-title">OAS Spread by Sector</div>', unsafe_allow_html=True)
        fig_cs = go.Figure(go.Bar(
            x=df_cs["avg_oas_bps"],
            y=df_cs["sector"],
            orientation="h",
            marker_color=ACCENT,
            marker_line_width=0,
            text=df_cs["avg_oas_bps"].apply(lambda x: f"{x:.0f}"),
            textposition="outside",
            textfont=dict(size=10),
        ))
        _chart_layout(fig_cs, title="Avg OAS Spread by Sector (bps)", height=320)
        fig_cs.update_layout(
            xaxis_title="Avg OAS (bps)",
            yaxis=dict(autorange="reversed", showgrid=False, tickfont=dict(size=10)),
        )
        st.plotly_chart(fig_cs, use_container_width=True)

# ===========================================================================
# TAB 4 — RISK DASHBOARD
# ===========================================================================

with tab_risk:
    dur = fetch_duration_risk()
    conc = fetch_concentration()

    c_left, c_right = st.columns(2)

    with c_left:
        if dur["error"]:
            st.error(f"Duration risk error: {dur['error']}")
        elif dur["data"] is not None and not dur["data"].empty:
            df_dur = dur["data"]
            fig_dv01 = go.Figure(go.Bar(
                x=df_dur["maturity_bucket"],
                y=df_dur["total_dv01"],
                marker_color=ACCENT,
                marker_line_width=0,
                text=df_dur["total_dv01"].apply(lambda x: f"${x:,.0f}"),
                textposition="outside",
                textfont=dict(size=10),
            ))
            _chart_layout(fig_dv01, title="DV01 by Maturity Bucket", height=300)
            fig_dv01.update_layout(yaxis_title="DV01 ($)")
            st.plotly_chart(fig_dv01, use_container_width=True)
        else:
            st.info("No duration data available.")

    with c_right:
        if conc["error"]:
            st.error(f"Concentration error: {conc['error']}")
        elif conc["sector_data"] is not None and not conc["sector_data"].empty:
            df_sec = conc["sector_data"].sort_values("total_benchmark_weight", ascending=True)
            fig_conc = go.Figure(go.Bar(
                x=df_sec["total_benchmark_weight"],
                y=df_sec["sector"],
                orientation="h",
                marker_color=ACCENT,
                marker_line_width=0,
                text=df_sec["total_benchmark_weight"].apply(lambda x: f"{x:.4f}"),
                textposition="outside",
                textfont=dict(size=10),
            ))
            _chart_layout(fig_conc, title="Sector Concentration (Benchmark Weight)", height=300)
            fig_conc.update_layout(
                xaxis_title="Benchmark Weight",
                yaxis=dict(showgrid=False, tickfont=dict(size=10)),
            )
            st.plotly_chart(fig_conc, use_container_width=True)

    if conc["issuer_data"] is not None and not conc["issuer_data"].empty:
        st.markdown('<div class="section-title">Top Issuer Concentrations</div>', unsafe_allow_html=True)
        df_iss = conc["issuer_data"].copy()
        df_iss["total_mv"] = df_iss["total_mv"].apply(lambda x: f"${x:,.0f}")
        df_iss["total_benchmark_weight"] = df_iss["total_benchmark_weight"].apply(lambda x: f"{x:.4f}")
        df_iss.columns = ["Issuer", "Market Value", "Benchmark Weight"]
        st.dataframe(df_iss, use_container_width=True, hide_index=True)

    st.markdown('<div class="section-title">Rate Stress Test</div>', unsafe_allow_html=True)
    shock_bps = st.selectbox(
        "Scenario",
        options=[50, 100, 200, -50, -100],
        index=1,
        format_func=lambda x: f"+{x} bps" if x > 0 else f"{x} bps",
        label_visibility="collapsed",
    )
    st_result = fetch_stress(shock_bps)

    if st_result["error"]:
        st.error(f"Stress test error: {st_result['error']}")
    elif st_result["data"] is not None and not st_result["data"].empty:
        df_st = st_result["data"]
        total_pnl = df_st["pnl_impact"].sum()
        total_mv_st = df_st["holding_market_value"].sum()
        pnl_pct = total_pnl / total_mv_st * 100 if total_mv_st > 0 else 0

        st.metric(
            label=f"Estimated P&L Impact — {'+' if shock_bps > 0 else ''}{shock_bps} bps parallel shift",
            value=format_currency(total_pnl),
            delta=f"{pnl_pct:.2f}% of MV" if total_mv_st > 0 else None,
            delta_color="inverse",
        )

        df_plot = df_st.head(20).copy()
        bar_colors = [NEG_COLOR if v < 0 else POS_COLOR for v in df_plot["pnl_impact"]]
        fig_stress = go.Figure(go.Bar(
            x=df_plot["issuer_name"],
            y=df_plot["pnl_impact"],
            marker_color=bar_colors,
            marker_line_width=0,
        ))
        _chart_layout(
            fig_stress,
            title=f"P&L Impact by Issuer — {'+' if shock_bps > 0 else ''}{shock_bps} bps Scenario (Top 20)",
            height=340,
        )
        fig_stress.update_layout(
            xaxis=dict(tickangle=-40, tickfont=dict(size=9)),
            yaxis_title="P&L Impact ($)",
        )
        st.plotly_chart(fig_stress, use_container_width=True)
    else:
        st.info("No stress test data available.")
