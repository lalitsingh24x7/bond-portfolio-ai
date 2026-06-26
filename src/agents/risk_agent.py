import pandas as pd
from utils.sql_runner import run_query, tbl

_PRICES = tbl("fact_bond_daily_prices")
_HOLDINGS = tbl("fact_portfolio_holdings")
_BOND = tbl("dim_bond")
# dim_issuer is not used — issuer_name/sector/region are already in dim_bond

_LATEST_DATE = f"(SELECT MAX(pricing_date) FROM {_PRICES})"

# Compute maturity bucket from maturity_date (years to maturity from today)
_MATURITY_BUCKET = """
    CASE
        WHEN DATEDIFF(b.maturity_date, CURRENT_DATE) / 365.25 < 2   THEN '0-2y'
        WHEN DATEDIFF(b.maturity_date, CURRENT_DATE) / 365.25 < 5   THEN '2-5y'
        WHEN DATEDIFF(b.maturity_date, CURRENT_DATE) / 365.25 < 10  THEN '5-10y'
        ELSE '10y+'
    END
"""


def yield_curve_analysis() -> dict:
    """Avg YTM, OAS, and duration grouped by computed maturity bucket."""
    sql = f"""
    SELECT
        {_MATURITY_BUCKET}             AS maturity_bucket,
        AVG(p.ytm)                     AS avg_ytm,
        AVG(p.oas)                     AS avg_oas_bps,
        AVG(p.mod_duration)            AS avg_duration,
        COUNT(*)                       AS bond_count
    FROM {_PRICES} p
    JOIN {_BOND} b ON p.ibbgid = b.ibbgid
    WHERE p.pricing_date = {_LATEST_DATE}
      AND b.is_current = TRUE
    GROUP BY maturity_bucket
    ORDER BY maturity_bucket
    """
    df, err = run_query(sql)
    return {"data": df, "error": err, "analysis_type": "yield_curve"}


def credit_spread_analysis() -> dict:
    """OAS spread statistics grouped by sector for the latest pricing date."""
    sql = f"""
    SELECT
        b.sector,
        AVG(p.oas)     AS avg_oas_bps,
        MIN(p.oas)     AS min_oas_bps,
        MAX(p.oas)     AS max_oas_bps,
        COUNT(*)       AS bond_count
    FROM {_HOLDINGS} h
    JOIN {_PRICES} p  ON h.ibbgid = p.ibbgid
    JOIN {_BOND} b    ON h.ibbgid = b.ibbgid
    WHERE p.pricing_date = {_LATEST_DATE}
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
    sql = f"""
    SELECT
        {_MATURITY_BUCKET}                                                   AS maturity_bucket,
        SUM(h.holding_market_value)                                          AS total_mv,
        AVG(p.mod_duration)                                                  AS avg_duration,
        SUM(p.mod_duration * h.holding_market_value * 0.0001)                AS total_dv01
    FROM {_HOLDINGS} h
    JOIN {_PRICES} p  ON h.ibbgid = p.ibbgid AND h.pricing_date = p.pricing_date
    JOIN {_BOND} b    ON h.ibbgid = b.ibbgid
    WHERE h.pricing_date = {_LATEST_DATE}
      AND b.is_current   = TRUE
    GROUP BY maturity_bucket
    ORDER BY maturity_bucket
    """
    df, err = run_query(sql)
    return {"data": df, "error": err, "analysis_type": "duration_risk"}


def concentration_risk() -> dict:
    """
    Top issuer and sector concentrations by holding market value.
    Issuer name and sector come from dim_bond (no dim_issuer join needed).
    """
    issuer_sql = f"""
    SELECT
        b.issuer_name,
        SUM(h.holding_market_value)  AS total_mv,
        SUM(h.benchmark_weight)      AS total_benchmark_weight
    FROM {_HOLDINGS} h
    JOIN {_BOND} b ON h.ibbgid = b.ibbgid AND b.is_current = TRUE
    WHERE h.pricing_date = {_LATEST_DATE}
    GROUP BY b.issuer_name
    ORDER BY total_mv DESC
    LIMIT 20
    """
    sector_sql = f"""
    SELECT
        b.sector,
        SUM(h.holding_market_value)  AS total_mv,
        SUM(h.benchmark_weight)      AS total_benchmark_weight
    FROM {_HOLDINGS} h
    JOIN {_BOND} b ON h.ibbgid = b.ibbgid AND b.is_current = TRUE
    WHERE h.pricing_date = {_LATEST_DATE}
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
    """
    sql = f"""
    SELECT
        b.ibbgid,
        b.issuer_name,
        h.holding_market_value,
        p.mod_duration,
        ROUND(-p.mod_duration * {rate_shock_bps} / 10000.0 * h.holding_market_value, 2)
            AS pnl_impact
    FROM {_HOLDINGS} h
    JOIN {_PRICES} p  ON h.ibbgid = p.ibbgid AND h.pricing_date = p.pricing_date
    JOIN {_BOND} b    ON h.ibbgid = b.ibbgid
    WHERE h.pricing_date = {_LATEST_DATE}
      AND b.is_current   = TRUE
    ORDER BY pnl_impact ASC
    LIMIT 50
    """
    df, err = run_query(sql)
    return {
        "data": df,
        "error": err,
        "analysis_type": "stress_test",
        "rate_shock_bps": rate_shock_bps,
    }
