import json
import pandas as pd
import pytest
from unittest.mock import patch, MagicMock


# ---------------------------------------------------------------------------
# Helpers to build fake Databricks serving-endpoint responses
# ---------------------------------------------------------------------------

def _stop_response(text):
    """A final assistant turn (finish_reason == 'stop')."""
    return {
        "choices": [{
            "finish_reason": "stop",
            "message": {"role": "assistant", "content": text},
        }]
    }


def _tool_call_response(tool_name, arguments: dict, call_id="call_1"):
    """An assistant turn requesting a tool call (finish_reason == 'tool_calls')."""
    return {
        "choices": [{
            "finish_reason": "tool_calls",
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": call_id,
                    "type": "function",
                    "function": {
                        "name": tool_name,
                        "arguments": json.dumps(arguments),
                    },
                }],
            },
        }]
    }


# ---------------------------------------------------------------------------
# _df_to_records
# ---------------------------------------------------------------------------

class TestDfToRecords:
    def test_converts_dataframe(self):
        from agents.orchestrator import _df_to_records
        df = pd.DataFrame([{"a": 1, "b": 2}])
        assert _df_to_records(df) == [{"a": 1, "b": 2}]

    def test_recurses_into_dict(self):
        from agents.orchestrator import _df_to_records
        df = pd.DataFrame([{"x": 10}])
        out = _df_to_records({"data": df, "error": None})
        assert out == {"data": [{"x": 10}], "error": None}

    def test_passes_through_scalars(self):
        from agents.orchestrator import _df_to_records
        assert _df_to_records("hello") == "hello"


# ---------------------------------------------------------------------------
# _dispatch routing
# ---------------------------------------------------------------------------

class TestDispatch:
    def test_routes_to_genie(self):
        from agents.orchestrator import _dispatch
        with patch("agents.orchestrator.query_genie", return_value={"results": [{"x": 1}]}) as mg:
            out = _dispatch("call_genie_agent", {"question": "top holdings?"})
        mg.assert_called_once_with("top holdings?")
        assert json.loads(out) == {"results": [{"x": 1}]}

    def test_routes_to_risk_yield_curve(self):
        from agents.orchestrator import _dispatch
        fake = {"data": pd.DataFrame([{"bucket": "5-10"}]), "error": None}
        with patch("agents.orchestrator.yield_curve_analysis", return_value=fake) as my:
            out = _dispatch("call_risk_agent", {"analysis_type": "yield_curve"})
        my.assert_called_once()
        assert json.loads(out)["data"] == [{"bucket": "5-10"}]

    def test_risk_stress_test_passes_shock(self):
        from agents.orchestrator import _dispatch
        with patch("agents.orchestrator.stress_test", return_value={"data": None}) as ms:
            _dispatch("call_risk_agent", {"analysis_type": "stress_test", "rate_shock_bps": 200})
        ms.assert_called_once_with(rate_shock_bps=200)

    def test_unknown_tool_returns_error(self):
        from agents.orchestrator import _dispatch
        out = json.loads(_dispatch("call_nonsense", {}))
        assert "error" in out


# ---------------------------------------------------------------------------
# run_orchestrator — full loop, Databricks call mocked
# ---------------------------------------------------------------------------

@pytest.fixture
def no_workspace_client():
    """Stub out WorkspaceClient so no real Databricks connection is attempted."""
    with patch("agents.orchestrator.WorkspaceClient", return_value=MagicMock()):
        yield


class TestRunOrchestrator:
    def test_direct_answer_no_tools(self, no_workspace_client):
        from agents.orchestrator import run_orchestrator
        with patch("agents.orchestrator._query", return_value=_stop_response("Portfolio looks healthy.")):
            result = run_orchestrator("How is my portfolio?")
        assert result["answer"] == "Portfolio looks healthy."
        assert result["sources"] == []
        assert result["tool_results"] == []

    def test_single_tool_call_then_answer(self, no_workspace_client):
        from agents.orchestrator import run_orchestrator
        responses = [
            _tool_call_response("call_genie_agent", {"question": "top 5 holdings"}),
            _stop_response("Here are the top 5 holdings."),
        ]
        with patch("agents.orchestrator._query", side_effect=responses), \
             patch("agents.orchestrator.query_genie", return_value={"results": [{"cusip": "037833100"}]}):
            result = run_orchestrator("Show top 5 holdings")

        assert result["answer"] == "Here are the top 5 holdings."
        assert result["sources"] == ["call_genie_agent"]
        assert result["tool_results"][0]["tool"] == "call_genie_agent"
        assert result["tool_results"][0]["input"] == {"question": "top 5 holdings"}

    def test_history_is_threaded_in(self, no_workspace_client):
        from agents.orchestrator import run_orchestrator
        captured = {}

        def fake_query(w, messages, tools, max_tokens):
            captured["messages"] = messages
            return _stop_response("ok")

        history = [
            {"role": "user", "content": "earlier question"},
            {"role": "assistant", "content": "earlier answer"},
        ]
        with patch("agents.orchestrator._query", side_effect=fake_query):
            run_orchestrator("new question", chat_history=history)

        roles = [m["role"] for m in captured["messages"]]
        # system + 2 history + 1 new user
        assert roles == ["system", "user", "assistant", "user"]
        assert captured["messages"][-1]["content"] == "new question"

    def test_tool_result_appended_with_tool_role(self, no_workspace_client):
        from agents.orchestrator import run_orchestrator
        seen_messages = []

        def fake_query(w, messages, tools, max_tokens):
            seen_messages.append(list(messages))
            if len(seen_messages) == 1:
                return _tool_call_response("call_risk_agent", {"analysis_type": "duration_risk"})
            return _stop_response("done")

        with patch("agents.orchestrator._query", side_effect=fake_query), \
             patch("agents.orchestrator.duration_risk_analysis", return_value={"data": None, "error": None}):
            run_orchestrator("duration risk?")

        # On the second call, the messages must include a 'tool' role result
        second_call_roles = [m["role"] for m in seen_messages[1]]
        assert "tool" in second_call_roles
