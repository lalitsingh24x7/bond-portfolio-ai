import pandas as pd


def format_currency(value: float, decimals: int = 2) -> str:
    return f"${value:,.{decimals}f}"


def format_bps(value: float) -> str:
    return f"{value:.1f} bps"


def format_pct(value: float) -> str:
    return f"{value:.2f}%"


def format_millions(value: float) -> str:
    return f"${value / 1_000_000:.1f}M"


def agent_response_to_markdown(response: dict) -> str:
    """Convert an orchestrator response dict to markdown for Streamlit display."""
    parts = [response.get("answer", "")]
    sources = response.get("sources", [])
    if sources:
        unique = list(dict.fromkeys(sources))
        parts.append("\n**Sources:** " + ", ".join(f"`{s}`" for s in unique))
    return "\n\n".join(p for p in parts if p)


def holdings_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Append a TOTAL summary row to a holdings DataFrame."""
    if df is None or df.empty:
        return df
    summary = pd.DataFrame([{
        "cusip": "TOTAL",
        "issuer_name": "",
        "market_value": df["market_value"].sum() if "market_value" in df.columns else 0,
        "weight": df["weight"].sum() if "weight" in df.columns else 0,
    }])
    return pd.concat([df, summary], ignore_index=True)
