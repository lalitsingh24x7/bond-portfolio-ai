import json
import re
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

# Databricks serving endpoint name.
#
# Measured tool-calling reliability (5 trials x 3 scenarios, 2026-10-18):
#   databricks-gpt-oss-120b                 15/15   avg 1.2s
#   databricks-qwen35-122b-a10b             15/15   avg 1.6s
#   databricks-meta-llama-3-3-70b-instruct  15/15   avg 1.1s
#   databricks-llama-4-maverick             10/15   - emits tool calls as prose
#                                                     once chat history exists
#   databricks-deepseek-v4-flash-0731        0/15   - rejects the tools payload
#
# maverick passes the first question every time and fails follow-ups, which is
# why the Chat tab looked fine until someone asked a second question.
ENDPOINT_NAME = "databricks-gpt-oss-120b"

# Hard cap on model round-trips per question. Without it, a model that keeps
# returning tool_calls loops forever and the Streamlit spinner never clears.
MAX_TOOL_ITERATIONS = 6

_TOOL_NAMES = ("call_genie_agent", "call_risk_agent")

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


def _coerce(value: str):
    """Turn a captured argument literal into an int, bool, or stripped string."""
    v = value.strip().strip(",")
    if len(v) >= 2 and v[0] in "\"'" and v[-1] == v[0]:
        return v[1:-1]
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    return v.strip("\"'")


def _content_text(content) -> str:
    """
    Normalise an assistant message's content to a string.

    Endpoints are inconsistent here: some return a plain string, others return
    a list of content blocks like [{"type": "text", "text": "..."}]. Passing a
    list to re.search raises TypeError, which previously surfaced as a crash in
    the Chat tab rather than an answer.
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                parts.append(block.get("text") or block.get("content") or "")
        return "".join(parts)
    return str(content)


def _parse_text_tool_call(content: str):
    """
    Recover a tool call that the model emitted as prose instead of a structured
    tool_call. Returns (tool_name, args_dict) or None.

    Some endpoints (notably databricks-llama-4-maverick once chat history is
    present) return finish_reason="stop" with a body like:
        call_genie_agent(question="Apple Inc holdings")
    Taken at face value that string becomes the user-visible answer, so the
    tool never runs and the UI prints the plumbing. Recover it instead.
    """
    if not content:
        return None

    for name in _TOOL_NAMES:
        # JSON form: {"name": "call_genie_agent", "arguments": {...}}
        for key in ("arguments", "parameters"):
            m = re.search(
                r'\{[^{}]*"name"\s*:\s*"' + name + r'"[^{}]*"' + key + r'"\s*:\s*(\{.*?\})',
                content,
                re.DOTALL,
            )
            if m:
                try:
                    return name, json.loads(m.group(1))
                except json.JSONDecodeError:
                    pass

        # Llama tag form: <function=call_genie_agent{"question": "..."}>
        m = re.search(re.escape(name) + r"\s*(\{.*?\})", content, re.DOTALL)
        if m:
            try:
                return name, json.loads(m.group(1))
            except json.JSONDecodeError:
                pass

        # Call form: call_genie_agent(question="Apple Inc holdings")
        m = re.search(re.escape(name) + r"\s*\(([^()]*)\)", content)
        if m:
            args = {
                k: _coerce(v)
                for k, v in re.findall(
                    r"(\w+)\s*=\s*(\"[^\"]*\"|'[^']*'|[^,\s]+)", m.group(1)
                )
            }
            if not args:
                bare = m.group(1).strip().strip("\"'")
                args = {"question": bare} if name == "call_genie_agent" and bare else {}
            return name, args

    return None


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

    def _run_tool(tool_name: str, tool_input: dict, call_id: str) -> None:
        """Dispatch one tool call and append its result as a tool message."""
        sources_called.append(tool_name)
        result_str = _dispatch(tool_name, tool_input)
        tool_results_log.append({
            "tool": tool_name,
            "input": tool_input,
            "result": json.loads(result_str),
        })
        messages.append({
            "role": "tool",
            "tool_call_id": call_id,
            "content": result_str,
        })

    for iteration in range(MAX_TOOL_ITERATIONS):
        response = _query(w, messages, _TOOLS, max_tokens=4096)

        choice = response["choices"][0]
        finish_reason = choice["finish_reason"]
        msg = choice["message"]

        if finish_reason == "tool_calls":
            messages.append(msg)
            for tc in (msg.get("tool_calls") or []):
                _run_tool(
                    tc["function"]["name"],
                    json.loads(tc["function"]["arguments"]),
                    tc["id"],
                )
            continue

        if finish_reason == "stop":
            content = _content_text(msg.get("content"))

            # The model may describe a tool call in prose rather than emitting a
            # structured one. Recover it instead of showing the user the plumbing.
            recovered = _parse_text_tool_call(content)
            if recovered:
                tool_name, tool_input = recovered
                call_id = f"recovered_{iteration}"
                # Replay it as a well-formed tool_calls turn so the endpoint
                # accepts the tool result that follows.
                messages.append({
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": tool_name,
                            "arguments": json.dumps(tool_input),
                        },
                    }],
                })
                _run_tool(tool_name, tool_input, call_id)
                continue

            return {
                "answer": content,
                "sources": sources_called,
                "tool_results": tool_results_log,
            }

        # Any other finish_reason (e.g. "length") - stop and report it.
        return {
            "answer": _content_text(msg.get("content"))
                      or f"The model stopped unexpectedly (finish_reason={finish_reason!r}).",
            "sources": sources_called,
            "tool_results": tool_results_log,
        }

    # Iteration cap reached: the model kept asking for tools without answering.
    return {
        "answer": (
            "I gathered the data but could not produce a final answer "
            f"within {MAX_TOOL_ITERATIONS} steps. The raw tool results are below."
        ),
        "sources": sources_called,
        "tool_results": tool_results_log,
    }
