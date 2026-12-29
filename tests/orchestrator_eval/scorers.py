"""
Deterministic code scorers for the orchestrator routing eval.

Each scorer is a pure function of (inputs, outputs, expectations) and returns
"yes" / "no" / None, where None means "not applicable to this case" and is
excluded from the pass rate rather than counted as a failure.

The signature is keyword-only and matches what `mlflow.genai.evaluate` passes
to a custom scorer, so adding MLflow later is a matter of decorating these with
@scorer - no rewrite. They are kept free of MLflow imports so the standalone
runner works without that dependency.

  inputs       {"question": str, "history": list[dict]}
  outputs      the dict returned by run_orchestrator
  expectations {"expect_tool": str, "expect_args": dict}
"""

from __future__ import annotations

YES, NO = "yes", "no"

TOOL_NAMES = ("call_genie_agent", "call_risk_agent")


def _first_call(outputs: dict) -> dict | None:
    results = outputs.get("tool_results") or []
    return results[0] if results else None


def expected_tool(*, inputs=None, outputs=None, expectations=None, trace=None):
    """Did the supervisor route to the tool the question calls for?"""
    expected = (expectations or {}).get("expect_tool")
    if not expected:
        return None
    sources = outputs.get("sources") or []
    if expected == "none":
        return YES if not sources else NO
    return YES if expected in sources else NO


def expected_arguments(*, inputs=None, outputs=None, expectations=None, trace=None):
    """
    Did it pass the right arguments? Subset match: the case lists only the
    arguments that matter, extras are allowed.
    """
    wanted = (expectations or {}).get("expect_args")
    if not wanted:
        return None
    call = _first_call(outputs)
    if not call:
        return NO
    actual = call.get("input") or {}
    for key, value in wanted.items():
        if key not in actual:
            return NO
        got = actual[key]
        # The model may return "200" for an integer argument.
        if isinstance(value, int) and not isinstance(value, bool):
            try:
                if int(got) != value:
                    return NO
            except (TypeError, ValueError):
                return NO
        elif str(got).strip().lower() != str(value).strip().lower():
            return NO
    return YES


def no_tool_call_leaked(*, inputs=None, outputs=None, expectations=None, trace=None):
    """
    Did raw tool-call syntax end up in the user-visible answer? This is the
    maverick failure mode: finish_reason='stop' with the call written as prose.
    """
    answer = outputs.get("answer") or ""
    for name in TOOL_NAMES:
        if f"{name}(" in answer or f'"name": "{name}"' in answer:
            return NO
    return YES


def finished_within_cap(*, inputs=None, outputs=None, expectations=None, trace=None):
    """Did it produce a real answer rather than exhausting MAX_TOOL_ITERATIONS?"""
    answer = outputs.get("answer") or ""
    if "could not produce a final answer" in answer:
        return NO
    if "stopped unexpectedly" in answer:
        return NO
    return YES


def answered_at_all(*, inputs=None, outputs=None, expectations=None, trace=None):
    """A blank answer renders as an empty chat bubble."""
    return YES if (outputs.get("answer") or "").strip() else NO


def tool_called_at_most_once(*, inputs=None, outputs=None, expectations=None, trace=None):
    """
    A single-intent question should need one tool call. More than two suggests
    the model is looping, which costs latency and warehouse time.
    """
    if (expectations or {}).get("expect_tool") == "none":
        return None
    n = len(outputs.get("tool_results") or [])
    return YES if n <= 2 else NO


# Order here is the order shown in the report.
ALL_SCORERS = [
    expected_tool,
    expected_arguments,
    no_tool_call_leaked,
    finished_within_cap,
    answered_at_all,
    tool_called_at_most_once,
]
