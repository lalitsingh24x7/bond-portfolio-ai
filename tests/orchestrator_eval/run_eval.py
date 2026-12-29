"""
Orchestrator routing eval.

Calls the REAL serving endpoint with the real system prompt and tool
definitions, but STUBS the tools themselves. That isolates what is being
measured - does the supervisor pick the right tool with the right arguments -
from Genie latency and warehouse state, keeping each case to a couple of
seconds instead of 30.

Scored by the deterministic code scorers in scorers.py. No LLM judge, no
drift, no cost beyond the routing call itself.

Usage:
    python tests/orchestrator_eval/run_eval.py
    python tests/orchestrator_eval/run_eval.py --only risk_stress_200
    python tests/orchestrator_eval/run_eval.py --model databricks-llama-4-maverick
    python tests/orchestrator_eval/run_eval.py --repeat 3 --report eval.json

--model re-runs the same cases against a different endpoint, which is how the
current endpoint was chosen. --repeat exposes non-determinism: a model that
passes once and fails twice is not a model you want routing production traffic.

Exit code is 0 only if every scorer passes on every case.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).parent))

import yaml  # noqa: E402
import agents.orchestrator as orch  # noqa: E402
from scorers import ALL_SCORERS  # noqa: E402

CASES = Path(__file__).with_name("cases.yaml")

# Canned tool results. Shaped like the real thing so the model has something
# plausible to summarise, but cheap and deterministic.
_FAKE_GENIE = {
    "sql": "SELECT issuer_name, holding_market_value FROM ...",
    "description": "Top holdings by market value.",
    "results": [
        {"issuer_name": "Apple Inc", "holding_market_value": "4.25E7",
         "benchmark_weight": "8.2", "sector": "Technology"},
        {"issuer_name": "Microsoft Corp", "holding_market_value": "3.82E7",
         "benchmark_weight": "7.4", "sector": "Technology"},
    ],
    "error": None,
}


def _fake_risk(analysis_type):
    import pandas as pd
    return {
        "data": pd.DataFrame([{"maturity_bucket": "0-2y", "value": 1.0}]),
        "error": None,
        "analysis_type": analysis_type,
    }


def _stub_tools(stack: ExitStack):
    """Replace every tool with a canned result; the LLM call stays real."""
    stack.enter_context(patch.object(orch, "query_genie", lambda q: _FAKE_GENIE))
    for fn_name, atype in [
        ("yield_curve_analysis", "yield_curve"),
        ("credit_spread_analysis", "credit_spread"),
        ("duration_risk_analysis", "duration_risk"),
        ("stress_test", "stress_test"),
    ]:
        stack.enter_context(
            patch.object(orch, fn_name, lambda *a, _t=atype, **k: _fake_risk(_t))
        )
    stack.enter_context(patch.object(orch, "concentration_risk", lambda: {
        "issuer_data": None, "sector_data": None,
        "error": None, "analysis_type": "concentration_risk",
    }))


def run_case(case: dict) -> tuple[dict, float]:
    inputs = {"question": case["question"], "history": case.get("history") or []}
    t0 = time.time()
    with ExitStack() as stack:
        _stub_tools(stack)
        try:
            outputs = orch.run_orchestrator(
                case["question"], chat_history=case.get("history")
            )
        except Exception as exc:  # noqa: BLE001 - a crash scores as failure
            outputs = {"answer": f"EXCEPTION: {type(exc).__name__}: {exc}",
                       "sources": [], "tool_results": []}
    return inputs, outputs, time.time() - t0


def score_case(inputs, outputs, case) -> dict:
    expectations = {
        "expect_tool": case.get("expect_tool"),
        "expect_args": case.get("expect_args"),
    }
    return {
        s.__name__: s(inputs=inputs, outputs=outputs, expectations=expectations)
        for s in ALL_SCORERS
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma-separated case ids")
    ap.add_argument("--model", help="override ENDPOINT_NAME for this run")
    ap.add_argument("--repeat", type=int, default=1,
                    help="run each case N times to expose non-determinism")
    ap.add_argument("--report", help="write a JSON report here")
    args = ap.parse_args()

    if args.model:
        orch.ENDPOINT_NAME = args.model

    cases = yaml.safe_load(CASES.read_text())["cases"]
    if args.only:
        wanted = {c.strip() for c in args.only.split(",")}
        cases = [c for c in cases if c["id"] in wanted]
        if not cases:
            print("no matching case ids", file=sys.stderr)
            return 2

    print(f"Endpoint : {orch.ENDPOINT_NAME}")
    print(f"Cases    : {len(cases)} x {args.repeat} run(s)\n")

    per_scorer = defaultdict(lambda: {"yes": 0, "no": 0})
    rows, latencies, failures = [], [], 0
    started = time.time()

    for i, case in enumerate(cases, 1):
        for attempt in range(args.repeat):
            inputs, outputs, elapsed = run_case(case)
            latencies.append(elapsed)
            scores = score_case(inputs, outputs, case)

            bad = [k for k, v in scores.items() if v == "no"]
            failures += bool(bad)
            for name, verdict in scores.items():
                if verdict in ("yes", "no"):
                    per_scorer[name][verdict] += 1

            tag = f"{i}/{len(cases)}" + (f".{attempt + 1}" if args.repeat > 1 else "")
            status = "PASS" if not bad else "FAIL"
            got = outputs.get("sources") or ["(none)"]
            print(f"[{tag}] {status}  {case['id']:<26} {elapsed:5.1f}s  -> {','.join(got)}")
            if bad:
                print(f"            failed: {', '.join(bad)}")
                call = (outputs.get('tool_results') or [{}])[0]
                if call:
                    print(f"            args  : {call.get('input')}")
                print(f"            answer: {(outputs.get('answer') or '')[:110]!r}")

            rows.append({
                "id": case["id"],
                "attempt": attempt + 1,
                "question": case["question"],
                "elapsed_seconds": round(elapsed, 2),
                "sources": outputs.get("sources"),
                "tool_args": (outputs.get("tool_results") or [{}])[0].get("input"),
                "scores": scores,
                "failed_scorers": bad,
            })

    total_runs = len(rows)
    print(f"\n{total_runs - failures}/{total_runs} cases fully passed "
          f"in {time.time() - started:.0f}s")

    print("\nPass rate by scorer:")
    for name, tally in per_scorer.items():
        n = tally["yes"] + tally["no"]
        pct = 100 * tally["yes"] / n if n else 0
        print(f"  {name:28} {tally['yes']:>3}/{n:<3} {pct:5.1f}%")

    if latencies:
        print(f"\nLatency: mean {statistics.mean(latencies):.1f}s  "
              f"median {statistics.median(latencies):.1f}s  "
              f"max {max(latencies):.1f}s")

    if args.report:
        Path(args.report).write_text(json.dumps({
            "endpoint": orch.ENDPOINT_NAME,
            "cases": len(cases),
            "repeat": args.repeat,
            "fully_passed": total_runs - failures,
            "total_runs": total_runs,
            "scorer_pass_rates": {
                k: {"yes": v["yes"], "no": v["no"]} for k, v in per_scorer.items()
            },
            "latency_seconds": {
                "mean": round(statistics.mean(latencies), 2),
                "median": round(statistics.median(latencies), 2),
                "max": round(max(latencies), 2),
            } if latencies else None,
            "runs": rows,
        }, indent=2))
        print(f"report written to {args.report}")

    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
