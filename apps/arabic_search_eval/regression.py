"""Compare explicit synthetic title benchmark runs; no publication or approval."""

import argparse
import json
from pathlib import Path
from statistics import mean

from .evaluation import load_fixture, score

QUALITY = ("precision_at_5", "recall_at_5", "reciprocal_rank")


def _result_rows(report, fixture, digest):
    if (
        type(report) is not dict
        or report.get("schema_version") != 1
        or report.get("fixture_sha256") != digest
        or not isinstance(report.get("ranking_version"), str)
        or not report["ranking_version"]
        or type(report.get("queries")) is not list
        or len(report["queries"]) != len(fixture["queries"])
    ):
        raise ValueError("incompatible_benchmark_report")
    expected = {q["id"]: q for q in fixture["queries"]}
    known = {row["id"] for row in fixture["records"]}
    output = {}
    for row in report["queries"]:
        if type(row) is not dict or type(row.get("id")) is not str:
            raise ValueError("invalid_query_result")
        ident = row["id"]
        if ident not in expected or ident in output:
            raise ValueError("invalid_query_identity")
        judge = expected[ident]
        hits = row.get("improved")
        error = row.get("error")
        if (
            row.get("expected") != judge["expected"]
            or row.get("invalid_query") is not ("expected_error" in judge)
            or type(hits) is not list
            or any(type(hit) is not str or hit not in known for hit in hits)
            or len(hits) != len(set(hits))
            or "error" not in row
            or (error is not None and type(error) is not str)
        ):
            raise ValueError("incompatible_query_result")
        output[ident] = (hits, error)
    return output


def _summary(rows, side):
    positive = [row for row in rows if row["expected"]]
    negative = [row for row in rows if not row["expected"] and not row["invalid_query"]]
    summary = {metric: mean(row[side + "_score"][metric] for row in positive) for metric in QUALITY}
    summary.update(
        judged_query_hit_coverage=sum(row[side + "_score"]["recall_at_5"] > 0 for row in positive)
        / len(positive),
        exact_order_queries=sum(
            row[side + "_score"]["exact_order"] for row in rows if not row["invalid_query"]
        ),
        negative_false_positive_queries=sum(bool(row[side]) for row in negative),
        error_mismatch_queries=sum(not row[side + "_error_matches"] for row in rows),
    )
    return summary


def compare_reports(before, after):
    """Recompute both result windows against the same fixed authored judgements.

    Captured ranking versions identify the stated input runs, not an execution
    attestation. No stored summary, acceptance flag or metric is trusted here.
    """
    fixture, digest = load_fixture()
    old = _result_rows(before, fixture, digest)
    new = _result_rows(after, fixture, digest)
    rows = []
    for judge in fixture["queries"]:
        ident = judge["id"]
        left, left_error = old[ident]
        right, right_error = new[ident]
        expected = judge["expected"]
        a, b = score(expected, left), score(expected, right)
        rows.append(
            {
                "id": ident,
                "expected": list(expected),
                "invalid_query": "expected_error" in judge,
                "before": list(left),
                "after": list(right),
                "added": [hit for hit in right if hit not in left],
                "removed": [hit for hit in left if hit not in right],
                "before_error": left_error,
                "after_error": right_error,
                "before_error_matches": left_error == judge.get("expected_error"),
                "after_error_matches": right_error == judge.get("expected_error"),
                "before_score": a,
                "after_score": b,
                "changed": left != right or left_error != right_error,
                "delta": {
                    metric: None if a[metric] is None else b[metric] - a[metric]
                    for metric in QUALITY
                },
            }
        )
    a, b = _summary(rows, "before"), _summary(rows, "after")
    return {
        "status": "COMPARISON_ONLY_NOT_ACCEPTANCE",
        "fixture_sha256": digest,
        "before_version": before["ranking_version"],
        "after_version": after["ranking_version"],
        "query_count": len(rows),
        "changed_queries": sum(row["changed"] for row in rows),
        "before_summary": a,
        "after_summary": b,
        "summary_delta": {metric: b[metric] - a[metric] for metric in a},
        "queries": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            compare_reports(
                json.loads(args.before.read_text(encoding="utf-8")),
                json.loads(args.after.read_text(encoding="utf-8")),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
