"""Compare comment multisets for core-equivalent broker observations.

Rows without a broker operation ID can only be compared at report level. This
module matches exact comment values first and treats the remaining values as a
multiset difference; it never claims that an unmatched pair is the same event.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import re
from typing import Any


def _comment(row: dict[str, Any]) -> str | None:
    value = row.get("comment")
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("COMMENT_TEXT_INVALID")
    return value


def _comment_key(value: str | None) -> tuple[int, str]:
    return (0, "") if value is None else (1, value)


def _core(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items()
            if key not in ("comment", "source_row")}


def _source_rows(variant: dict[str, Any]) -> list[dict[str, Any]]:
    rows = variant.get("rows")
    if not isinstance(rows, list) or not rows:
        raise ValueError("COMMENT_VARIANT_ROWS_INVALID")
    for row in rows:
        if not isinstance(row, dict) or type(row.get("source_row")) is not int or row["source_row"] < 1:
            raise ValueError("COMMENT_SOURCE_ROW_INVALID")
        _comment(row)
    if any(_core(row) != _core(rows[0]) for row in rows[1:]):
        raise ValueError("COMMENT_CORE_GROUP_INVALID")
    return rows


def compare_comment_variants(variants: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare report variants by exact comment multisets.

    Exact comment values are paired first, independent of source row order.
    Remaining comment values are paired deterministically only to display the
    report-level difference. Such pairs do not establish operation identity.
    """
    if not isinstance(variants, list) or len(variants) < 2:
        raise ValueError("COMMENT_VARIANTS_INVALID")
    if any(not isinstance(variant, dict) for variant in variants):
        raise ValueError("COMMENT_VARIANTS_INVALID")
    sources: list[tuple[str, list[dict[str, Any]]]] = []
    base_rows = _source_rows(variants[0])
    base_core = _core(base_rows[0])
    base_multiplicity = len(base_rows)
    for variant in variants:
        source = variant.get("sha256")
        if not isinstance(source, str) or not re.fullmatch(r"[0-9a-f]{64}", source):
            raise ValueError("COMMENT_SOURCE_ID_INVALID")
        rows = _source_rows(variant)
        if len(rows) != base_multiplicity:
            raise ValueError("COMMENT_MULTIPLICITY_CHANGED")
        if _core(rows[0]) != base_core:
            raise ValueError("COMMENT_CORE_GROUP_INVALID")
        sources.append((source, rows))

    first_source, first_rows = sources[0]
    pairs: list[dict[str, Any]] = []
    different_multisets = 0

    for other_source, other_rows in sources[1:]:
        left_by_comment: dict[str | None, list[dict[str, Any]]] = defaultdict(list)
        right_by_comment: dict[str | None, list[dict[str, Any]]] = defaultdict(list)
        for row in first_rows:
            left_by_comment[_comment(row)].append(row)
        for row in other_rows:
            right_by_comment[_comment(row)].append(row)
        for rows in (*left_by_comment.values(), *right_by_comment.values()):
            rows.sort(key=lambda row: row["source_row"])

        left_counts = Counter({comment: len(rows)
                               for comment, rows in left_by_comment.items()})
        right_counts = Counter({comment: len(rows)
                                for comment, rows in right_by_comment.items()})
        if left_counts != right_counts:
            different_multisets += 1

        common = set(left_by_comment) & set(right_by_comment)
        for comment in sorted(common, key=_comment_key):
            count = min(len(left_by_comment[comment]), len(right_by_comment[comment]))
            for _ in range(count):
                left = left_by_comment[comment].pop(0)
                right = right_by_comment[comment].pop(0)
                pairs.append({
                    "source_a": first_source, "row_a": left["source_row"],
                    "comment_a": comment, "source_b": other_source,
                    "row_b": right["source_row"], "comment_b": comment,
                    "comments_differ": False, "basis": "EXACT_COMMENT_VALUE",
                })

        remaining_left = [row for comment in sorted(left_by_comment, key=_comment_key)
                          for row in left_by_comment[comment]]
        remaining_right = [row for comment in sorted(right_by_comment, key=_comment_key)
                           for row in right_by_comment[comment]]
        if len(remaining_left) != len(remaining_right):
            raise ValueError("COMMENT_MULTIPLICITY_CHANGED")
        for left, right in zip(remaining_left, remaining_right):
            left_comment = _comment(left)
            right_comment = _comment(right)
            if left_comment == right_comment:
                raise ValueError("COMMENT_MATCHING_INVARIANT")
            pairs.append({
                "source_a": first_source, "row_a": left["source_row"],
                "comment_a": left_comment, "source_b": other_source,
                "row_b": right["source_row"], "comment_b": right_comment,
                "comments_differ": True, "basis": "MULTISET_REMAINDER_ONLY",
            })

    different = sum(pair["comments_differ"] for pair in pairs)
    identical = len(pairs) - different
    return {
        "comparison_pairs": len(pairs),
        "different_comment_text_pairs": different,
        "identical_comment_text_pairs": identical,
        "different_comment_multisets": different_multisets,
        "pairs": pairs,
        "operation_identity_proven": False,
    }


def summarize_comment_groups(groups: list[list[dict[str, Any]]]) -> dict[str, int]:
    """Aggregate explicit comparison results; never infer differences from slots."""
    totals = Counter()
    for variants in groups:
        result = compare_comment_variants(variants)
        totals["comparison_pairs"] += result["comparison_pairs"]
        totals["different_comment_text_pairs"] += result["different_comment_text_pairs"]
        totals["identical_comment_text_pairs"] += result["identical_comment_text_pairs"]
        totals["different_comment_multisets"] += result["different_comment_multisets"]
    return dict(totals)
