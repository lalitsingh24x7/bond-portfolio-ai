"""
Live property tests for the risk agent.

These run the real SQL against a real warehouse. They assert PROPERTIES that
hold whatever the data is - orderings, signs, cross-checks against an
independently computed oracle - rather than hardcoded numbers, so they keep
working after a reseed or a load of real holdings.

Excluded from the default run by `addopts = -m "not live"` in pyproject.toml.
Run them with:

    pytest -m live
    pytest -m live -k stress

Needs DATABRICKS_HOST / DATABRICKS_TOKEN / DATABRICKS_HTTP_PATH, read from
.env.local by config.py. Note the env file is read in Python rather than
exported from Git Bash, which mangles the leading slash of the warehouse path
into a Windows path.
"""

import math

import pandas as pd
import pytest

from config import get_settings
from utils.sql_runner import run_query, tbl
from agents.risk_agent import (
    yield_curve_analysis,
    credit_spread_analysis,
    duration_risk_analysis,
    concentration_risk,
    stress_test,
)

pytestmark = pytest.mark.live

EXPECTED_BUCKET_ORDER = ["0-2y", "2-5y", "5-10y", "10y+"]


def _require_credentials():
    cfg = get_settings()
    if not cfg.databricks_host or not cfg.databricks_token:
        pytest.skip("DATABRICKS_HOST / DATABRICKS_TOKEN not configured")
    if not cfg.databricks_http_path:
        pytest.skip("DATABRICKS_HTTP_PATH not configured")
    return cfg


@pytest.fixture(scope="session", autouse=True)
def warm_warehouse():
    """
    Serverless warehouses idle-stop; the first query cold-starts for ~30s and
    the connector retries for up to 900s, so an unwarmed suite looks hung.
    One cheap query up front absorbs that.
    """
    _require_credentials()
    df, err = run_query("SELECT 1 AS ok")
    if err:
        pytest.skip(f"warehouse unreachable: {err}")
    return df


def _scalar(sql):
    df, err = run_query(sql)
    assert err is None, f"query failed: {err}"
    assert df is not None and not df.empty
    return df.iloc[0, 0]


# ---------------------------------------------------------------------------
# Data invariants - these are properties of the load, not of the code
# ---------------------------------------------------------------------------

class TestDataInvariants:
    def test_fact_tables_share_a_max_pricing_date(self):
        prices = _scalar(f"SELECT MAX(pricing_date) FROM {tbl('fact_bond_daily_prices')}")
        holdings = _scalar(f"SELECT MAX(pricing_date) FROM {tbl('fact_portfolio_holdings')}")
        assert prices == holdings, (
            f"prices max={prices} but holdings max={holdings}; the risk queries "
            "anchor on the prices table and filter holdings by it, so a mismatch "
            "silently empties three panels"
        )

    def test_one_current_row_per_bond(self):
        n = _scalar(f"""
            SELECT COUNT(*) FROM (
                SELECT ibbgid FROM {tbl('dim_bond')}
                WHERE is_current = TRUE
                GROUP BY ibbgid HAVING COUNT(*) > 1
            )
        """)
        assert n == 0, f"{n} ibbgids have more than one is_current row (double counting)"

    def test_every_held_bond_has_a_price_row(self):
        n = _scalar(f"""
            SELECT COUNT(*)
            FROM {tbl('fact_portfolio_holdings')} h
            LEFT JOIN {tbl('fact_bond_daily_prices')} p
              ON h.ibbgid = p.ibbgid AND h.pricing_date = p.pricing_date
            WHERE p.ibbgid IS NULL
              AND h.pricing_date = (
                SELECT MAX(pricing_date) FROM {tbl('fact_portfolio_holdings')}
              )
        """)
        assert n == 0, f"{n} held bonds have no price row; INNER joins drop them silently"


# ---------------------------------------------------------------------------
# Output properties
# ---------------------------------------------------------------------------

class TestBucketOrdering:
    @pytest.mark.parametrize("fn", [yield_curve_analysis, duration_risk_analysis])
    def test_buckets_come_back_chronological(self, fn):
        result = fn()
        assert result["error"] is None, result["error"]
        buckets = list(result["data"]["maturity_bucket"])
        expected = [b for b in EXPECTED_BUCKET_ORDER if b in buckets]
        assert buckets == expected, (
            f"{fn.__name__} returned {buckets}, expected {expected}. "
            "Alphabetical ordering puts 10y+ second and scrambles the curve."
        )


class TestStressTestProperties:
    def test_sign_and_monotonicity(self):
        """
        Long-only portfolio: rates up means prices down. P&L must fall as the
        shock rises, and a rally must be positive.
        """
        totals = {}
        for shock in (-50, 100, 200):
            r = stress_test(rate_shock_bps=shock)
            assert r["error"] is None, r["error"]
            totals[shock] = r["data"]["pnl_impact"].sum()

        assert totals[-50] > 0, f"a rally should gain, got {totals[-50]:,.0f}"
        assert totals[100] < 0, f"+100bps should lose, got {totals[100]:,.0f}"
        assert totals[200] < totals[100], (
            f"+200bps ({totals[200]:,.0f}) should lose more than "
            f"+100bps ({totals[100]:,.0f})"
        )

    def test_matches_an_independent_oracle(self):
        """
        Recompute P&L straight from the base tables and compare per bond.
        Two independent calculations agreeing is far stronger evidence than
        either on its own. Tolerance allows for convexity if it is ever added.
        """
        shock = 100
        result = stress_test(rate_shock_bps=shock)
        assert result["error"] is None, result["error"]
        got = result["data"]

        oracle_sql = f"""
        SELECT
            b.ibbgid,
            -p.mod_duration * {shock} / 10000.0 * h.holding_market_value AS expected_pnl
        FROM {tbl('fact_portfolio_holdings')} h
        JOIN {tbl('fact_bond_daily_prices')} p
          ON h.ibbgid = p.ibbgid AND h.pricing_date = p.pricing_date
        JOIN {tbl('dim_bond')} b
          ON h.ibbgid = b.ibbgid AND b.is_current = TRUE
        WHERE h.pricing_date = (
            SELECT MAX(pricing_date) FROM {tbl('fact_bond_daily_prices')}
        )
        """
        oracle, err = run_query(oracle_sql)
        assert err is None, err

        merged = got.merge(oracle, on="ibbgid", how="inner")
        assert not merged.empty, "no overlap between stress output and oracle"

        for _, row in merged.iterrows():
            assert math.isclose(
                float(row["pnl_impact"]), float(row["expected_pnl"]), rel_tol=0.02
            ), (
                f"{row['ibbgid']}: agent said {row['pnl_impact']:,.2f}, "
                f"oracle says {row['expected_pnl']:,.2f}"
            )

    def test_zero_shock_is_zero_pnl(self):
        r = stress_test(rate_shock_bps=0)
        assert r["error"] is None, r["error"]
        assert abs(r["data"]["pnl_impact"].sum()) < 1e-6


class TestConcentrationProperties:
    def test_grouping_does_not_drop_holdings(self):
        """
        The sector breakdown must account for every held bond's weight. A
        shortfall means the dim_bond INNER join dropped rows - the exact
        failure that makes the dashboard quietly understate exposure.
        """
        result = concentration_risk()
        assert result["error"] is None, result["error"]
        grouped = float(result["sector_data"]["total_benchmark_weight"].sum())

        ungrouped = float(_scalar(f"""
            SELECT SUM(h.benchmark_weight)
            FROM {tbl('fact_portfolio_holdings')} h
            JOIN {tbl('dim_bond')} b
              ON h.ibbgid = b.ibbgid AND b.is_current = TRUE
            WHERE h.pricing_date = (
                SELECT MAX(pricing_date) FROM {tbl('fact_portfolio_holdings')}
            )
        """))
        assert math.isclose(grouped, ungrouped, rel_tol=1e-6), (
            f"sector weights sum to {grouped}, holdings sum to {ungrouped}"
        )

    def test_issuer_concentration_is_sorted_descending(self):
        result = concentration_risk()
        mv = list(result["issuer_data"]["total_mv"])
        assert mv == sorted(mv, reverse=True), "issuer concentration is not ranked"


class TestNoMissingValues:
    @pytest.mark.parametrize("fn,key", [
        (yield_curve_analysis, "data"),
        (credit_spread_analysis, "data"),
        (duration_risk_analysis, "data"),
        (stress_test, "data"),
        (concentration_risk, "issuer_data"),
        (concentration_risk, "sector_data"),
    ])
    def test_numeric_columns_have_no_nulls(self, fn, key):
        result = fn()
        assert result["error"] is None, result["error"]
        df = result[key]
        assert isinstance(df, pd.DataFrame) and not df.empty
        numeric = df.select_dtypes(include="number")
        nulls = numeric.isna().sum()
        bad = {c: int(n) for c, n in nulls.items() if n}
        assert not bad, f"{fn.__name__}[{key}] has nulls in numeric columns: {bad}"
