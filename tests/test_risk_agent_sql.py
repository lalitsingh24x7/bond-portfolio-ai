"""
Offline assertions on the SQL the risk agent builds.

tests/test_risk_agent.py mocks run_query and checks the returned dict, so the
SQL string itself is never examined - a query with a broken join, a scrambled
sort or a hardcoded schema passes every one of those tests. These tests capture
the SQL instead and assert on its text. Still fully offline: no warehouse, no
credentials, milliseconds.

What is deliberately NOT here: whether the SQL returns correct numbers. That
needs real data and lives in tests/live/test_risk_agent_live.py.
"""

import re

import pytest
from types import SimpleNamespace
from unittest.mock import patch

import agents.risk_agent as ra
import utils.sql_runner as sr

# Every analysis entry point, by name, so failures say which one broke.
ANALYSES = [
    "yield_curve_analysis",
    "credit_spread_analysis",
    "duration_risk_analysis",
    "concentration_risk",
    "stress_test",
]


def capture_sql(fn_name, settings=None, **kwargs) -> list[str]:
    """Call an analysis function and return every SQL string it issued."""
    seen: list[str] = []

    def fake_run_query(sql):
        seen.append(sql)
        return (None, "stubbed - not executed")

    ctx = patch.object(sr, "get_settings", return_value=settings) if settings else None
    with patch.object(ra, "run_query", fake_run_query):
        if ctx:
            with ctx:
                getattr(ra, fn_name)(**kwargs)
        else:
            getattr(ra, fn_name)(**kwargs)
    return seen


def all_sql(settings=None) -> str:
    """Concatenated SQL from every analysis function."""
    out = []
    for name in ANALYSES:
        out.extend(capture_sql(name, settings=settings))
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Maturity buckets must sort chronologically, not alphabetically
# ---------------------------------------------------------------------------

class TestBucketOrdering:
    @pytest.mark.parametrize("fn_name", ["yield_curve_analysis", "duration_risk_analysis"])
    def test_no_alphabetical_bucket_sort(self, fn_name):
        """
        ORDER BY maturity_bucket sorts the label as a string, giving
        0-2y, 10y+, 2-5y, 5-10y - which plots the yield curve against a
        scrambled x-axis.
        """
        for sql in capture_sql(fn_name):
            assert not re.search(r"ORDER\s+BY\s+maturity_bucket\b", sql, re.I), (
                f"{fn_name} sorts buckets alphabetically"
            )

    @pytest.mark.parametrize("fn_name", ["yield_curve_analysis", "duration_risk_analysis"])
    def test_orders_by_a_numeric_rank(self, fn_name):
        for sql in capture_sql(fn_name):
            assert re.search(r"ORDER\s+BY\s+MIN\s*\(", sql, re.I), (
                f"{fn_name} should order buckets by a numeric rank"
            )


# ---------------------------------------------------------------------------
# Catalog and schema must follow settings, not be frozen at import
# ---------------------------------------------------------------------------

class TestNoHardcodedSchema:
    @pytest.mark.parametrize("fn_name", ANALYSES)
    def test_uses_configured_catalog_and_schema(self, fn_name):
        """
        Table names must be resolved per call. Binding them to module constants
        at import time makes a prod process query the dev marts.
        """
        prod = SimpleNamespace(databricks_catalog="prod_catalog",
                               databricks_schema="gold_prod")
        joined = "\n".join(capture_sql(fn_name, settings=prod))
        assert "gold_dev" not in joined, f"{fn_name} leaked gold_dev"
        assert "demo_catalog" not in joined, f"{fn_name} leaked demo_catalog"
        assert "prod_catalog.gold_prod" in joined, f"{fn_name} ignored settings"


# ---------------------------------------------------------------------------
# The risk agent is read-only
# ---------------------------------------------------------------------------

class TestReadOnly:
    @pytest.mark.parametrize("verb", ["INSERT", "UPDATE", "DELETE", "DROP", "MERGE",
                                      "TRUNCATE", "ALTER", "CREATE"])
    def test_no_write_statements(self, verb):
        joined = all_sql()
        assert not re.search(rf"\b{verb}\b", joined, re.I), (
            f"a risk query contains {verb}"
        )


# ---------------------------------------------------------------------------
# rate_shock_bps is interpolated into SQL, and comes from an LLM tool call
# ---------------------------------------------------------------------------

class TestShockInjection:
    @pytest.mark.parametrize("payload", [
        "100; DROP TABLE x",
        "1 OR 1=1",
        "100)--",
        None,
        3.7,
        "abc",
    ])
    def test_non_integer_shock_is_rejected_or_neutralised(self, payload):
        """
        Either refuse the value, or coerce it so nothing dangerous reaches SQL.
        A float like 3.7 may legitimately be coerced to 3.
        """
        try:
            sql = "\n".join(capture_sql("stress_test", rate_shock_bps=payload))
        except (ValueError, TypeError):
            return  # rejected outright - acceptable
        for verb in ("DROP", "DELETE", "INSERT", "UPDATE", "--", ";"):
            assert verb not in sql.upper().replace("\n", " ") or verb in (";",), (
                f"{payload!r} put {verb!r} into the SQL"
            )
        assert "DROP" not in sql.upper()
        assert "1=1" not in sql

    @pytest.mark.parametrize("shock", [100, 200, -50, 0])
    def test_valid_shocks_still_work(self, shock):
        sql = "\n".join(capture_sql("stress_test", rate_shock_bps=shock))
        assert f"* {shock} /" in sql or f"* {shock}/" in sql


# ---------------------------------------------------------------------------
# Invariants every query must respect
# ---------------------------------------------------------------------------

class TestQueryInvariants:
    @pytest.mark.parametrize("fn_name", ANALYSES)
    def test_filters_to_current_bond_rows(self, fn_name):
        """dim_bond is SCD2; without is_current the joins fan out."""
        for sql in capture_sql(fn_name):
            if "dim_bond" in sql:
                assert re.search(r"is_current\s*=\s*TRUE", sql, re.I), (
                    f"{fn_name} joins dim_bond without is_current"
                )

    @pytest.mark.parametrize("fn_name", ANALYSES)
    def test_anchors_on_latest_pricing_date(self, fn_name):
        for sql in capture_sql(fn_name):
            assert re.search(r"MAX\s*\(\s*pricing_date\s*\)", sql, re.I), (
                f"{fn_name} does not anchor on the latest pricing_date"
            )


# ---------------------------------------------------------------------------
# concentration_risk runs two queries - either can fail
# ---------------------------------------------------------------------------

class TestConcentrationPartialFailure:
    def _run(self, side_effect):
        with patch.object(ra, "run_query", side_effect=side_effect):
            return ra.concentration_risk()

    def test_second_query_failure_propagates(self, sample_bonds_df):
        result = self._run([(sample_bonds_df, None), (None, "sector query failed")])
        assert result["error"] == "sector query failed"
        assert result["issuer_data"] is not None

    def test_both_queries_failing_reports_an_error(self):
        result = self._run([(None, "issuer boom"), (None, "sector boom")])
        assert result["error"] in ("issuer boom", "sector boom")
        assert result["issuer_data"] is None
        assert result["sector_data"] is None

    def test_both_succeeding_has_no_error(self, sample_bonds_df):
        result = self._run([(sample_bonds_df, None), (sample_bonds_df, None)])
        assert result["error"] is None
