"""
Live benchmark suite for the Genie space.

For each question in questions.yaml this:
  1. asks Genie the question,
  2. runs the case's ground-truth SQL against the same warehouse,
  3. checks every ground-truth row is present in Genie's answer.

Comparing against freshly computed SQL - rather than values written into the
YAML - is how the Databricks console's Benchmarks tab works, and it means the
suite survives a reseed, a data reload or a change of as-of date.

Matching is deliberately tolerant, because Genie legitimately returns extra
columns, different column names and a different row order:
  - a ground-truth row matches if every one of its values appears somewhere in
    one of Genie's rows,
  - numbers compare numerically (4.25E7 == 42500000.0) with a small tolerance,
  - strings compare case-insensitively, allowing one to contain the other
    ("Apple Inc" vs "Apple Inc.").

It needs a real warehouse and costs roughly 20-40 seconds per question, so it
is deliberately kept out of pytest.

Usage:
    python tests/genie_benchmarks/run_benchmarks.py
    python tests/genie_benchmarks/run_benchmarks.py --only top_holdings,bond_count
    python tests/genie_benchmarks/run_benchmarks.py --report report.json

Exit code is 0 only if every case passes, so CI can gate on it.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

import yaml  # noqa: E402
from agents.genie_agent import query_genie  # noqa: E402
from config import get_settings  # noqa: E402
from utils.sql_runner import run_query  # noqa: E402

QUESTIONS = Path(__file__).with_name("questions.yaml")
REL_TOL = 1e-4


def _as_number(value):
    """Return value as a float, or None if it isn't numeric."""
    if isinstance(value, bool):
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _values_match(expected, actual) -> bool:
    e_num, a_num = _as_number(expected), _as_number(actual)
    if e_num is not None and a_num is not None:
        return math.isclose(e_num, a_num, rel_tol=REL_TOL, abs_tol=1e-6)
    if e_num is not None or a_num is not None:
        return False
    e_str = str(expected).strip().lower()
    a_str = str(actual).strip().lower()
    if not e_str or not a_str:
        return e_str == a_str
    return e_str == a_str or e_str in a_str or a_str in e_str


def _row_values(row) -> list:
    if isinstance(row, dict):
        return list(row.values())
    if isinstance(row, (list, tuple)):
        return list(row)
    return [row]


def _row_is_covered(expected_row: dict, genie_rows: list) -> bool:
    """True if some Genie row contains every value of this ground-truth row."""
    expected_values = [v for v in expected_row.values() if v is not None]
    for genie_row in genie_rows:
        actual_values = _row_values(genie_row)
        if all(any(_values_match(e, a) for a in actual_values) for e in expected_values):
            return True
    return False


def _check(case: dict, result: dict, expected_rows: list | None,
           expected_error: str | None) -> tuple[bool, list[str]]:
    problems: list[str] = []

    if result.get("error"):
        return False, [f"genie error: {result['error']}"]
    if expected_error:
        return False, [f"ground-truth SQL failed: {expected_error}"]

    sql = (result.get("sql") or "").lower()
    if not sql:
        problems.append("no SQL returned")
    for table in case.get("expect_tables", []):
        if table.lower() not in sql:
            problems.append(f"SQL missing table {table!r}")

    genie_rows = result.get("results") or []
    if not genie_rows:
        problems.append("Genie returned no rows")

    for expected_row in (expected_rows or []):
        if not _row_is_covered(expected_row, genie_rows):
            shown = {k: v for k, v in list(expected_row.items())[:3]}
            problems.append(f"expected row not found in answer: {shown}")

    return (not problems), problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma-separated case ids to run")
    ap.add_argument("--report", help="write a JSON report to this path")
    args = ap.parse_args()

    cfg = get_settings()
    if not cfg.genie_space_id:
        print("GENIE_SPACE_ID is not set - nothing to benchmark.", file=sys.stderr)
        return 2

    cases = yaml.safe_load(QUESTIONS.read_text())["cases"]
    if args.only:
        wanted = {c.strip() for c in args.only.split(",")}
        cases = [c for c in cases if c["id"] in wanted]
        missing = wanted - {c["id"] for c in cases}
        if missing:
            print(f"unknown case ids: {', '.join(sorted(missing))}", file=sys.stderr)
            return 2

    print(f"Genie space: {cfg.genie_space_id}")
    print(f"Catalog     : {cfg.databricks_catalog}.{cfg.databricks_schema}")
    print(f"Running {len(cases)} benchmark case(s)\n")

    report = []
    passed = 0
    started = time.time()

    for i, case in enumerate(cases, 1):
        t0 = time.time()

        expected_rows, expected_error = None, None
        if case.get("expected_sql"):
            sql = case["expected_sql"].format(
                catalog=cfg.databricks_catalog, schema=cfg.databricks_schema
            )
            df, expected_error = run_query(sql)
            if df is not None:
                expected_rows = df.to_dict(orient="records")

        try:
            result = query_genie(case["question"])
        except Exception as exc:  # noqa: BLE001 - a crash is a failed case
            result = {"error": f"{type(exc).__name__}: {exc}"}
        elapsed = time.time() - t0

        ok, problems = _check(case, result, expected_rows, expected_error)
        passed += ok
        print(f"[{i}/{len(cases)}] {'PASS' if ok else 'FAIL'}  {case['id']:<18} "
              f"{elapsed:5.1f}s  {case['question']}")
        for p in problems:
            print(f"           - {p}")

        report.append({
            "id": case["id"],
            "question": case["question"],
            "passed": ok,
            "problems": problems,
            "elapsed_seconds": round(elapsed, 1),
            "genie_sql": result.get("sql"),
            "genie_rows": len(result.get("results") or []),
            "expected_rows": len(expected_rows or []),
        })

    total = time.time() - started
    print(f"\n{passed}/{len(cases)} passed in {total:.0f}s")

    if args.report:
        Path(args.report).write_text(json.dumps({
            "space_id": cfg.genie_space_id,
            "catalog": f"{cfg.databricks_catalog}.{cfg.databricks_schema}",
            "passed": passed,
            "total": len(cases),
            "elapsed_seconds": round(total, 1),
            "cases": report,
        }, indent=2))
        print(f"report written to {args.report}")

    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
