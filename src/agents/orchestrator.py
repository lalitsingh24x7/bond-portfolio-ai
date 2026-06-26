import json
from databricks.sdk import WorkspaceClient
from config import get_settings
from agents.genie_agent import query_genie
from agents.risk_agent import (
    yield_curve_analysis,
    credit_spread_analysis,
    duration_risk_analysis,
    concentration_risk,
    stress_test,
)

ENDPOINT_NAME = "databricks-llama-4-maverick"  # Databricks serving endpoint name

_SYSTEM_PROMPT = """
You are a bond portfolio analyst assistant for a capital markets team.

You have two tools:
1. call_genie_agent — for data exploration, ad-hoc lookups, fund holdings, bond details,
   top holdings, and any natural language question that needs SQL-level data access.
2. call_risk_agent — for quantitative risk: yield curve shape, OAS/credit spread analysis,
   modified duration / DV01, issuer or sector concentration, and rate stress tests.

Routing rules:
- "show me", "list", "what is", "which bonds", "top holdings", "find", "lookup" → call_genie_agent
- "yield curve", "credit spread", "OAS", "duration", "DV01", "concentration",
  "stress test", "rate shock", "bps shock" → call_risk_agent
- Questions touching both data lookup AND risk analysis → call BOTH agents, then synthesize.

Output rules:
- Round monetary values to 2 decimal places.
- Express spreads in basis points (bps).
- Express weights as percentages.
- Always cite which agent or table produced each data point.
- If a tool returns an error, report it clearly and do not fabricate data.
"""

_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "call_genie_agent",
            "description": (
                "Query bond portfolio data using natural language via the Databricks Genie Space. "
                "Use for: fund holdings lookup, bond details, top holdings by weight, sector exposure, "
                "ad-hoc data exploration, or any tabular data question. "
                "Do NOT use for quantitative risk calculations."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "The natural language question to send to the Genie Space.",
                    }
                },
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "call_risk_agent",
            "description": (
                "Perform quantitative risk analysis using direct SQL on the bond portfolio. "
                "Use for: yield curve by maturity bucket, OAS/credit spread by sector or rating, "
                "modified duration and DV01, issuer/sector concentration, parallel rate stress tests."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "analysis_type": {
                        "type": "string",
                        "enum": [
                            "yield_curve",
                            "credit_spread",
                            "duration_risk",
                            "concentration_risk",
                            "stress_test",
                        ],
                        "description": "Which risk analysis function to run.",
                    },
                    "rate_shock_bps": {
                        "type": "integer",
                        "description": "Basis-point shock magnitude for stress_test. Negative = rally. Default 100.",
                    },
                },
                "required": ["analysis_type"],
            },
        },
    },
]


def _df_to_records(obj):
    """Recursively convert DataFrames to JSON-serializable records."""
    if hasattr(obj, "to_dict"):
        return obj.to_dict(orient="records")
    if isinstance(obj, dict):
        return {k: _df_to_records(v) for k, v in obj.items()}
    return obj


def _dispatch(tool_name: str, tool_input: dict) -> str:
    """Execute a tool call and return the result as a JSON string."""
    if tool_name == "call_genie_agent":
        result = query_genie(tool_input["question"])
        return json.dumps(result, default=str)

    if tool_name == "call_risk_agent":
        atype = tool_input.get("analysis_type", "yield_curve")
        if atype == "yield_curve":
            result = yield_curve_analysis()
        elif atype == "credit_spread":
            result = credit_spread_analysis()
        elif atype == "duration_risk":
            result = duration_risk_analysis()
        elif atype == "concentration_risk":
            result = concentration_risk()
        elif atype == "stress_test":
            shock = tool_input.get("rate_shock_bps", 100)
            result = stress_test(rate_shock_bps=shock)
        else:
            result = {"error": f"Unknown analysis_type: {atype}"}
        return json.dumps(_df_to_records(result), default=str)

    return json.dumps({"error": f"Unknown tool: {tool_name}"})


def _query(w: WorkspaceClient, messages: list, tools: list, max_tokens: int) -> dict:
    """
    Call the Databricks serving endpoint via the SDK's authenticated HTTP client.
    Uses /serving-endpoints/{name}/invocations directly, which supports tools
    even when the SDK's typed query() wrapper does not expose them yet.
    """
    return w.api_client.do(
        "POST",
        f"/serving-endpoints/{ENDPOINT_NAME}/invocations",
        body={
            "messages": messages,
            "tools": tools,
            "max_tokens": max_tokens,
        },
    )


def run_orchestrator(
    user_question: str,
    chat_history: list[dict] | None = None,
) -> dict:
    """
    Run the multi-agent orchestrator for a bond portfolio question.

    Args:
        user_question: Natural language question from the user.
        chat_history: Prior {"role": ..., "content": ...} messages for multi-turn context.

    Returns:
        {
          "answer": str,              # synthesized response
          "sources": list[str],       # names of tools called
          "tool_results": list[dict], # raw results from each tool call
        }
    """
    cfg = get_settings()
    w = WorkspaceClient(host=cfg.databricks_host or None, token=cfg.databricks_token or None)

    messages: list[dict] = [{"role": "system", "content": _SYSTEM_PROMPT}]
    for m in (chat_history or []):
        messages.append({"role": m["role"], "content": m["content"]})
    messages.append({"role": "user", "content": user_question})

    sources_called: list[str] = []
    tool_results_log: list[dict] = []

    while True:
        response = _query(w, messages, _TOOLS, max_tokens=4096)

        choice = response["choices"][0]
        finish_reason = choice["finish_reason"]
        msg = choice["message"]

        if finish_reason == "stop":
            return {
                "answer": msg.get("content") or "",
                "sources": sources_called,
                "tool_results": tool_results_log,
            }

        if finish_reason == "tool_calls":
            messages.append(msg)

            for tc in (msg.get("tool_calls") or []):
                tool_name = tc["function"]["name"]
                tool_input = json.loads(tc["function"]["arguments"])
                sources_called.append(tool_name)
                result_str = _dispatch(tool_name, tool_input)
                tool_results_log.append({
                    "tool": tool_name,
                    "input": tool_input,
                    "result": json.loads(result_str),
                })
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": result_str,
                })
            continue

        break

    return {
        "answer": "No response generated.",
        "sources": sources_called,
        "tool_results": tool_results_log,
    }
