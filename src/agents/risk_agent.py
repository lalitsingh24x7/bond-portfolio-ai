import pandas as pd
from utils.sql_runner import run_query, tbl

# Table names are resolved per call, NOT at import time. Binding them to
# module constants froze whichever catalog/schema was configured when the
# module was first imported, so a prod process that imported before its
# settings were applied would silently query the dev marts.
# dim_issuer is not used — issuer_name/sector/region are already in dim_bond


def _tables() -> tuple[str, str, str]:
    """(prices, holdings, bond) fully-qualified names for the current settings."""
    return (
        tbl("fact_bond_daily_prices"),
        tbl("fact_portfolio_holdings"),
        tbl("dim_bond"),
    )


def _latest_date(prices: str) -> str:
    return f"(SELECT MAX(pricing_date) FROM {prices})"


# Compute maturity bucket from maturity_date (years to maturity from today)
_MATURITY_BUCKET = """
    CASE
        WHEN DATEDIFF(b.maturity_date, CURRENT_DATE) / 365.25 < 2   THEN '0-2y'
        WHEN DATEDIFF(b.maturity_date, CURRENT_DATE) / 365.25 < 5   THEN '2-5y'
        WHEN DATEDIFF(b.maturity_date, CURRENT_DATE) / 365.25 < 10  THEN '5-10y'
        ELSE '10y+'
    END
"""

# Chronological rank for the buckets above. ORDER BY maturity_bucket sorts the
# label alphabetically — '0-2y', '10y+', '2-5y', '5-10y' — which plots the
# yield curve against a scrambled x-axis. Ordering by MIN() of this expression
# keeps the output columns unchanged.
_MATURITY_BUCKET_ORDER = """
    CASE
        WHEN DATEDIFF(b.maturity_date, CURRENT_DATE) / 365.25 < 2   THEN 1
        WHEN DATEDIFF(b.maturity_date, CURRENT_DATE) / 365.25 < 5   THEN 2
        WHEN DATEDIFF(b.maturity_date, CURRENT_DATE) / 365.25 < 10  THEN 3
        ELSE 4
    END
"""


def yield_curve_analysis() -> dict:
    """Avg YTM, OAS, and duration grouped by computed maturity bucket."""
    prices, _holdings, bond = _tables()
    sql = f"""
    SELECT
        {_MATURITY_BUCKET}             AS maturity_bucket,
        AVG(p.ytm)                     AS avg_ytm,
        AVG(p.oas)                     AS avg_oas_bps,
        AVG(p.mod_duration)            AS avg_duration,
        COUNT(*)                       AS bond_count
    FROM {prices} p
    JOIN {bond} b ON p.ibbgid = b.ibbgid
    WHERE p.pricing_date = {_latest_date(prices)}
      AND b.is_current = TRUE
    GROUP BY maturity_bucket
    ORDER BY MIN({_MATURITY_BUCKET_ORDER})
    """
    df, err = run_query(sql)
    return {"data": df, "error": err, "analysis_type": "yield_curve"}


def credit_spread_analysis() -> dict:
    """OAS spread statistics grouped by sector for the latest pricing date."""
    prices, holdings, bond = _tables()
    sql = f"""
    SELECT
        b.sector,
        AVG(p.oas)     AS avg_oas_bps,
        MIN(p.oas)     AS min_oas_bps,
        MAX(p.oas)     AS max_oas_bps,
        COUNT(*)       AS bond_count
    FROM {holdings} h
    JOIN {prices} p  ON h.ibbgid = p.ibbgid
    JOIN {bond} b    ON h.ibbgid = b.ibbgid
    WHERE p.pricing_date = {_latest_date(prices)}
      AND b.is_current   = TRUE
    GROUP BY b.sector
    ORDER BY avg_oas_bps DESC
    """
    df, err = run_query(sql)
    return {"data": df, "error": err, "analysis_type": "credit_spread"}


def duration_risk_analysis() -> dict:
    """
    Portfolio DV01 exposure by maturity bucket.
    DV01 = mod_duration * holding_market_value * 0.0001
    (fact_bond_daily_prices also has a pre-computed dv01 column as a cross-check)
    """
    prices, holdings, bond = _tables()
    sql = f"""
    SELECT
        {_MATURITY_BUCKET}                                                   AS maturity_bucket,
        SUM(h.holding_market_value)                                          AS total_mv,
        AVG(p.mod_duration)                                                  AS avg_duration,
        SUM(p.mod_duration * h.holding_market_value * 0.0001)                AS total_dv01
    FROM {holdings} h
    JOIN {prices} p  ON h.ibbgid = p.ibbgid AND h.pricing_date = p.pricing_date
    JOIN {bond} b    ON h.ibbgid = b.ibbgid
    WHERE h.pricing_date = {_latest_date(prices)}
      AND b.is_current   = TRUE
    GROUP BY maturity_bucket
    ORDER BY MIN({_MATURITY_BUCKET_ORDER})
    """
    df, err = run_query(sql)
    return {"data": df, "error": err, "analysis_type": "duration_risk"}


def concentration_risk() -> dict:
    """
    Top issuer and sector concentrations by holding market value.
    Issuer name and sector come from dim_bond (no dim_issuer join needed).
    """
    prices, holdings, bond = _tables()
    latest = _latest_date(prices)
    issuer_sql = f"""
    SELECT
        b.issuer_name,
        SUM(h.holding_market_value)  AS total_mv,
        SUM(h.benchmark_weight)      AS total_benchmark_weight
    FROM {holdings} h
    JOIN {bond} b ON h.ibbgid = b.ibbgid AND b.is_current = TRUE
    WHERE h.pricing_date = {latest}
    GROUP BY b.issuer_name
    ORDER BY total_mv DESC
    LIMIT 20
    """
    sector_sql = f"""
    SELECT
        b.sector,
        SUM(h.holding_market_value)  AS total_mv,
        SUM(h.benchmark_weight)      AS total_benchmark_weight
    FROM {holdings} h
    JOIN {bond} b ON h.ibbgid = b.ibbgid AND b.is_current = TRUE
    WHERE h.pricing_date = {latest}
    GROUP BY b.sector
    ORDER BY total_mv DESC
    """
    df_issuer, err1 = run_query(issuer_sql)
    df_sector, err2 = run_query(sector_sql)
    err = err1 or err2
    return {
        "issuer_data": df_issuer,
        "sector_data": df_sector,
        "error": err,
        "analysis_type": "concentration_risk",
    }


def stress_test(rate_shock_bps: int = 100) -> dict:
    """
    Estimate P&L impact of a parallel rate shock on top 50 positions.
    P&L impact = -mod_duration * (shock / 10000) * holding_market_value

    Raises:
        ValueError: if rate_shock_bps is not an integer. This value arrives
            from an LLM tool call, so it is attacker-influenced in the same
            way user input is, and it is interpolated into SQL below.
    """
    try:
        shock = int(rate_shock_bps)
    except (TypeError, ValueError):
        raise ValueError(
            f"rate_shock_bps must be an integer, got {rate_shock_bps!r}"
        ) from None

    prices, holdings, bond = _tables()
    sql = f"""
    SELECT
        b.ibbgid,
        b.issuer_name,
        h.holding_market_value,
        p.mod_duration,
        ROUND(-p.mod_duration * {shock} / 10000.0 * h.holding_market_value, 2)
            AS pnl_impact
    FROM {holdings} h
    JOIN {prices} p  ON h.ibbgid = p.ibbgid AND h.pricing_date = p.pricing_date
    JOIN {bond} b    ON h.ibbgid = b.ibbgid
    WHERE h.pricing_date = {_latest_date(prices)}
      AND b.is_current   = TRUE
    ORDER BY pnl_impact ASC
    LIMIT 50
    """
    df, err = run_query(sql)
    return {
        "data": df,
        "error": err,
        "analysis_type": "stress_test",
        "rate_shock_bps": shock,
    }
