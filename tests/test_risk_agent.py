import pandas as pd
import pytest
from unittest.mock import patch


class TestYieldCurveAnalysis:
    def test_returns_expected_keys(self, sample_bonds_df):
        with patch("agents.risk_agent.run_query", return_value=(sample_bonds_df, None)):
            from agents.risk_agent import yield_curve_analysis
            result = yield_curve_analysis()
        assert "data" in result
        assert "error" in result
        assert "analysis_type" in result
        assert result["analysis_type"] == "yield_curve"

    def test_success_has_no_error(self, sample_bonds_df):
        with patch("agents.risk_agent.run_query", return_value=(sample_bonds_df, None)):
            from agents.risk_agent import yield_curve_analysis
            result = yield_curve_analysis()
        assert result["error"] is None
        assert result["data"] is not None

    def test_propagates_query_error(self):
        with patch("agents.risk_agent.run_query", return_value=(None, "connection refused")):
            from agents.risk_agent import yield_curve_analysis
            result = yield_curve_analysis()
        assert result["data"] is None
        assert "connection refused" in result["error"]


class TestCreditSpreadAnalysis:
    def test_returns_correct_analysis_type(self, sample_bonds_df):
        with patch("agents.risk_agent.run_query", return_value=(sample_bonds_df, None)):
            from agents.risk_agent import credit_spread_analysis
            result = credit_spread_analysis()
        assert result["analysis_type"] == "credit_spread"

    def test_error_propagation(self):
        with patch("agents.risk_agent.run_query", return_value=(None, "timeout")):
            from agents.risk_agent import credit_spread_analysis
            result = credit_spread_analysis()
        assert result["data"] is None
        assert result["error"] == "timeout"


class TestDurationRiskAnalysis:
    def test_returns_correct_analysis_type(self, sample_bonds_df):
        with patch("agents.risk_agent.run_query", return_value=(sample_bonds_df, None)):
            from agents.risk_agent import duration_risk_analysis
            result = duration_risk_analysis()
        assert result["analysis_type"] == "duration_risk"

    def test_data_returned_on_success(self, sample_bonds_df):
        with patch("agents.risk_agent.run_query", return_value=(sample_bonds_df, None)):
            from agents.risk_agent import duration_risk_analysis
            result = duration_risk_analysis()
        assert isinstance(result["data"], pd.DataFrame)


class TestConcentrationRisk:
    def test_returns_two_dataframes(self, sample_bonds_df):
        with patch("agents.risk_agent.run_query", return_value=(sample_bonds_df, None)):
            from agents.risk_agent import concentration_risk
            result = concentration_risk()
        assert "issuer_data" in result
        assert "sector_data" in result
        assert result["analysis_type"] == "concentration_risk"

    def test_error_from_first_query_propagates(self, sample_bonds_df):
        # First query fails, second succeeds
        with patch(
            "agents.risk_agent.run_query",
            side_effect=[(None, "issuer query failed"), (sample_bonds_df, None)],
        ):
            from agents.risk_agent import concentration_risk
            result = concentration_risk()
        assert result["error"] == "issuer query failed"


class TestStressTest:
    def test_default_shock_is_100bps(self, sample_bonds_df):
        with patch("agents.risk_agent.run_query", return_value=(sample_bonds_df, None)):
            from agents.risk_agent import stress_test
            result = stress_test()
        assert result["rate_shock_bps"] == 100

    def test_custom_positive_shock(self, sample_bonds_df):
        with patch("agents.risk_agent.run_query", return_value=(sample_bonds_df, None)):
            from agents.risk_agent import stress_test
            result = stress_test(rate_shock_bps=200)
        assert result["rate_shock_bps"] == 200

    def test_negative_shock_rally_scenario(self, sample_bonds_df):
        with patch("agents.risk_agent.run_query", return_value=(sample_bonds_df, None)):
            from agents.risk_agent import stress_test
            result = stress_test(rate_shock_bps=-50)
        assert result["rate_shock_bps"] == -50

    def test_error_propagation(self):
        with patch("agents.risk_agent.run_query", return_value=(None, "warehouse offline")):
            from agents.risk_agent import stress_test
            result = stress_test()
        assert result["data"] is None
        assert "warehouse offline" in result["error"]


# ---------------------------------------------------------------------------
# tbl() - catalog/schema come from settings, not hardcoded constants
# ---------------------------------------------------------------------------

class TestTableReference:
    def test_uses_settings_catalog_and_schema(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        import utils.sql_runner as sr

        fake = SimpleNamespace(databricks_catalog="prod_catalog",
                               databricks_schema="gold_prod")
        with patch.object(sr, "get_settings", return_value=fake):
            assert sr.tbl("dim_bond") == "prod_catalog.gold_prod.dim_bond"

    def test_defaults_to_demo_catalog_gold_dev(self):
        from config import Settings
        s = Settings(_env_file=None)
        assert s.databricks_catalog == "demo_catalog"
        assert s.databricks_schema == "gold_dev"
