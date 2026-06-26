import pytest
import pandas as pd


@pytest.fixture
def sample_bonds_df():
    """Five-row bond DataFrame covering multiple sectors, ratings, and maturity buckets."""
    return pd.DataFrame([
        {
            "cusip": "037833100", "issuer_name": "Apple Inc", "credit_rating": "AA+",
            "maturity_bucket": "5-10", "yield_to_maturity": 4.25, "oas_spread": 45.0,
            "modified_duration": 7.2, "market_value": 1_000_000, "weight": 5.0,
            "sector": "Technology", "issuer_id": "I001", "pnl_impact": -72_000,
        },
        {
            "cusip": "594918104", "issuer_name": "Microsoft", "credit_rating": "AAA",
            "maturity_bucket": "5-10", "yield_to_maturity": 4.10, "oas_spread": 38.0,
            "modified_duration": 6.8, "market_value": 800_000, "weight": 4.0,
            "sector": "Technology", "issuer_id": "I002", "pnl_impact": -54_400,
        },
        {
            "cusip": "023135106", "issuer_name": "Amazon", "credit_rating": "A+",
            "maturity_bucket": "10+", "yield_to_maturity": 4.80, "oas_spread": 72.0,
            "modified_duration": 9.1, "market_value": 600_000, "weight": 3.0,
            "sector": "Consumer", "issuer_id": "I003", "pnl_impact": -54_600,
        },
        {
            "cusip": "717081103", "issuer_name": "Pfizer", "credit_rating": "A",
            "maturity_bucket": "2-5", "yield_to_maturity": 4.50, "oas_spread": 65.0,
            "modified_duration": 4.3, "market_value": 400_000, "weight": 2.0,
            "sector": "Healthcare", "issuer_id": "I004", "pnl_impact": -17_200,
        },
        {
            "cusip": "459200101", "issuer_name": "IBM", "credit_rating": "BBB+",
            "maturity_bucket": "0-2", "yield_to_maturity": 5.10, "oas_spread": 120.0,
            "modified_duration": 1.9, "market_value": 200_000, "weight": 1.0,
            "sector": "Technology", "issuer_id": "I005", "pnl_impact": -3_800,
        },
    ])


@pytest.fixture
def mock_genie_success():
    return {
        "sql": "SELECT cusip, issuer_name FROM dim_bond ORDER BY weight DESC LIMIT 5",
        "description": "Here are the top 5 bonds by weight.",
        "results": [{"cusip": "037833100", "issuer_name": "Apple Inc"}],
        "error": None,
    }


@pytest.fixture
def mock_genie_error():
    return {
        "sql": None,
        "description": None,
        "results": None,
        "error": "Genie start-conversation failed: 404 Not Found",
    }
