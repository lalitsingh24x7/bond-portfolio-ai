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

    def test_text_tool_call_is_recovered_not_shown(self, no_workspace_client):
        """
        Some endpoints return finish_reason='stop' with the tool call written out
        as prose. It must be dispatched, never surfaced as the answer.
        """
        from agents.orchestrator import run_orchestrator
        responses = [
            _stop_response('call_genie_agent(question="Apple Inc holdings")'),
            _stop_response("Apple Inc is 8.2% of the benchmark."),
        ]
        with patch("agents.orchestrator._query", side_effect=responses), \
             patch("agents.orchestrator.query_genie",
                   return_value={"results": [{"issuer_name": "Apple Inc"}]}) as mg:
            result = run_orchestrator("show me the holding of apple inc")

        mg.assert_called_once_with("Apple Inc holdings")
        assert result["answer"] == "Apple Inc is 8.2% of the benchmark."
        assert result["sources"] == ["call_genie_agent"]
        assert "call_genie_agent(" not in result["answer"]

    def test_recovered_call_is_replayed_as_tool_calls_turn(self, no_workspace_client):
        """The synthesized assistant turn must carry tool_calls so the tool
        message that follows references a real id."""
        from agents.orchestrator import run_orchestrator
        seen = []

        def fake_query(w, messages, tools, max_tokens):
            seen.append(list(messages))
            if len(seen) == 1:
                return _stop_response('call_risk_agent(analysis_type="stress_test", rate_shock_bps=200)')
            return _stop_response("done")

        with patch("agents.orchestrator._query", side_effect=fake_query), \
             patch("agents.orchestrator.stress_test", return_value={"data": None, "error": None}) as ms:
            run_orchestrator("run a 200 bps stress test")

        ms.assert_called_once_with(rate_shock_bps=200)
        assistant = [m for m in seen[1] if m["role"] == "assistant"][-1]
        tool_msg = [m for m in seen[1] if m["role"] == "tool"][-1]
        assert assistant["tool_calls"][0]["function"]["name"] == "call_risk_agent"
        assert tool_msg["tool_call_id"] == assistant["tool_calls"][0]["id"]

    def test_plain_answer_is_not_mistaken_for_a_tool_call(self, no_workspace_client):
        from agents.orchestrator import run_orchestrator
        text = "Here are the top 10 holdings by weight: Apple Inc at 8.2%."
        with patch("agents.orchestrator._query", return_value=_stop_response(text)):
            result = run_orchestrator("top holdings?")
        assert result["answer"] == text
        assert result["sources"] == []

    def test_iteration_cap_stops_runaway_tool_loop(self, no_workspace_client):
        """A model that only ever returns tool_calls must not loop forever."""
        from agents.orchestrator import run_orchestrator, MAX_TOOL_ITERATIONS
        call_count = {"n": 0}

        def always_tool(w, messages, tools, max_tokens):
            call_count["n"] += 1
            return _tool_call_response("call_genie_agent", {"question": "again"},
                                       call_id=f"c{call_count['n']}")

        with patch("agents.orchestrator._query", side_effect=always_tool), \
             patch("agents.orchestrator.query_genie", return_value={"results": []}):
            result = run_orchestrator("loop forever please")

        assert call_count["n"] == MAX_TOOL_ITERATIONS
        assert "could not produce a final answer" in result["answer"]
        assert len(result["tool_results"]) == MAX_TOOL_ITERATIONS

    def test_unexpected_finish_reason_is_reported(self, no_workspace_client):
        from agents.orchestrator import run_orchestrator
        truncated = {
            "choices": [{"finish_reason": "length",
                         "message": {"role": "assistant", "content": ""}}]
        }
        with patch("agents.orchestrator._query", return_value=truncated):
            result = run_orchestrator("something long")
        assert "finish_reason" in result["answer"]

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


class TestContentBlockNormalisation:
    """
    Some endpoints return `content` as a list of content blocks rather than a
    string. Passing that to re.search raised TypeError and crashed the Chat
    tab; found by the routing eval, not by any mocked test.
    """

    def test_list_content_does_not_crash(self, no_workspace_client):
        from agents.orchestrator import run_orchestrator
        blocks = {"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant",
            "content": [{"type": "text", "text": "Apple is 8.2% of the benchmark."}],
        }}]}
        with patch("agents.orchestrator._query", return_value=blocks):
            result = run_orchestrator("what is apple's weight?")
        assert result["answer"] == "Apple is 8.2% of the benchmark."

    def test_list_content_is_still_scanned_for_tool_calls(self, no_workspace_client):
        from agents.orchestrator import run_orchestrator
        blocks = {"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant",
            "content": [{"type": "text",
                         "text": 'call_genie_agent(question="Apple Inc holdings")'}],
        }}]}
        responses = [blocks, _stop_response("Apple Inc is 8.2%.")]
        with patch("agents.orchestrator._query", side_effect=responses), \
             patch("agents.orchestrator.query_genie", return_value={"results": []}) as mg:
            result = run_orchestrator("apple holdings")
        mg.assert_called_once_with("Apple Inc holdings")
        assert result["answer"] == "Apple Inc is 8.2%."

    def test_multiple_blocks_are_joined(self, no_workspace_client):
        from agents.orchestrator import run_orchestrator
        blocks = {"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant",
            "content": [{"type": "text", "text": "Part one. "},
                        {"type": "text", "text": "Part two."}],
        }}]}
        with patch("agents.orchestrator._query", return_value=blocks):
            result = run_orchestrator("tell me about the portfolio")
        assert result["answer"] == "Part one. Part two."
