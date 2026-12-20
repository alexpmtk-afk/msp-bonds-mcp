import unittest

from msp_bonds_vtb_reports.cash_comment_review import compare_comment_variants, summarize_comment_groups


def row(comment, source_row, amount="1.00"):
    return {"date": "2026-08-18", "market": "Основной рынок",
            "currency": "RUR", "operation_type": "Комиссия",
            "amount_decimal": amount, "comment": comment,
            "source_row": source_row}


def variant(sha, rows):
    return {"sha256": sha * 64, "rows": rows}


class CommentReviewTests(unittest.TestCase):
    def test_fourteen_comparison_slots_are_not_fourteen_differences(self):
        groups = []
        for index in range(14):
            comment_a = "старый комментарий" if index < 3 else "одинаковый"
            comment_b = "новый комментарий" if index < 3 else "одинаковый"
            groups.append([variant("a", [row(comment_a, index + 1)]),
                           variant("b", [row(comment_b, index + 51)])])
        result = summarize_comment_groups(groups)
        self.assertEqual(result["comparison_pairs"], 14)
        self.assertEqual(result["different_comment_text_pairs"], 3)
        self.assertEqual(result["identical_comment_text_pairs"], 11)
        self.assertEqual(result["different_comment_multisets"], 3)

    def test_same_multiset_in_different_source_order_is_not_a_conflict(self):
        result = compare_comment_variants([
            variant("a", [row("first", 8), row("second", 9)]),
            variant("b", [row("second", 2), row("first", 3)]),
        ])
        self.assertEqual(result["different_comment_text_pairs"], 0)
        self.assertEqual(result["identical_comment_text_pairs"], 2)
        self.assertEqual(result["different_comment_multisets"], 0)

    def test_none_and_empty_string_are_the_same_blank_comment(self):
        result = compare_comment_variants([
            variant("a", [row(None, 1)]), variant("b", [row("", 2)]),
        ])
        self.assertEqual(result["different_comment_text_pairs"], 0)
        self.assertEqual(result["identical_comment_text_pairs"], 1)

    def test_duplicate_occurrences_are_compared_as_multisets(self):
        result = compare_comment_variants([
            variant("a", [row("same", 2), row("same", 3)]),
            variant("b", [row("same", 8), row("other", 9)]),
        ])
        self.assertEqual(result["comparison_pairs"], 2)
        self.assertEqual(result["different_comment_text_pairs"], 1)
        self.assertEqual(result["identical_comment_text_pairs"], 1)
        self.assertFalse(result["operation_identity_proven"])

    def test_multiplicity_mismatch_blocks_comparison(self):
        with self.assertRaisesRegex(ValueError, "COMMENT_MULTIPLICITY_CHANGED"):
            compare_comment_variants([
                variant("a", [row("same", 1)]),
                variant("b", [row("same", 2), row("same", 3)]),
            ])

    def test_core_mismatch_blocks_comparison(self):
        with self.assertRaisesRegex(ValueError, "COMMENT_CORE_GROUP_INVALID"):
            compare_comment_variants([
                variant("a", [row("same", 1)]),
                variant("b", [row("same", 2, amount="2.00")]),
            ])


if __name__ == "__main__":
    unittest.main()
