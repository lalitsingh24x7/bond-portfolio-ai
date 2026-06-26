import pandas as pd
import pytest
from utils.formatters import (
    format_currency,
    format_bps,
    format_pct,
    format_millions,
    agent_response_to_markdown,
    holdings_summary,
)


class TestFormatCurrency:
    def test_basic_format(self):
        assert format_currency(1234567.89) == "$1,234,567.89"

    def test_zero(self):
        assert format_currency(0) == "$0.00"

    def test_negative(self):
        assert format_currency(-500.5) == "$-500.50"

    def test_custom_zero_decimals(self):
        assert format_currency(100, decimals=0) == "$100"


class TestFormatBps:
    def test_basic(self):
        assert format_bps(45.678) == "45.7 bps"

    def test_zero(self):
        assert format_bps(0) == "0.0 bps"

    def test_large_value(self):
        assert format_bps(300.0) == "300.0 bps"


class TestFormatPct:
    def test_basic(self):
        assert format_pct(12.345) == "12.35%"

    def test_zero(self):
        assert format_pct(0) == "0.00%"


class TestFormatMillions:
    def test_one_million(self):
        assert format_millions(1_000_000) == "$1.0M"

    def test_large_value(self):
        assert format_millions(500_000_000) == "$500.0M"


class TestAgentResponseToMarkdown:
    def test_answer_only(self):
        result = agent_response_to_markdown({"answer": "Hello", "sources": []})
        assert "Hello" in result

    def test_includes_sources(self):
        result = agent_response_to_markdown({
            "answer": "Some analysis",
            "sources": ["call_genie_agent", "call_risk_agent"],
        })
        assert "call_genie_agent" in result
        assert "call_risk_agent" in result

    def test_deduplicates_sources(self):
        result = agent_response_to_markdown({
            "answer": "Answer",
            "sources": ["call_genie_agent", "call_genie_agent"],
        })
        assert result.count("call_genie_agent") == 1

    def test_empty_answer(self):
        result = agent_response_to_markdown({"answer": "", "sources": []})
        assert isinstance(result, str)


class TestHoldingsSummary:
    def test_appends_total_row(self, sample_bonds_df):
        result = holdings_summary(sample_bonds_df)
        assert result.iloc[-1]["cusip"] == "TOTAL"
        assert result.iloc[-1]["market_value"] == sample_bonds_df["market_value"].sum()

    def test_weight_sum_in_total(self, sample_bonds_df):
        result = holdings_summary(sample_bonds_df)
        assert result.iloc[-1]["weight"] == pytest.approx(sample_bonds_df["weight"].sum())

    def test_returns_empty_df_unchanged(self):
        empty = pd.DataFrame()
        result = holdings_summary(empty)
        assert result.empty

    def test_returns_none_unchanged(self):
        result = holdings_summary(None)
        assert result is None
