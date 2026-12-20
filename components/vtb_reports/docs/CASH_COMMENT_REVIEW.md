# VTB cash comment review

The legacy import summary field `held_comment_pairs` is a comparison-slot
count. It is not a count of comment conflicts. The R4 review records core-
equivalent observations and keeps them held; the later R7 import receipt
preserves that historical count and must not be rewritten.

For comment review, compare exact comment multisets within a group whose other
business fields and multiplicity match. Match identical comment text without
depending on source row order. Treat a null value and an empty cell as the same
blank comment. Report these measures separately:

- `comparison_pairs`: number of occurrence slots compared;
- `different_comment_text_pairs`: pairs left after matching equal comment
  values in the source multisets;
- `identical_comment_text_pairs`: exact comment values matched;
- `different_comment_multisets`: source comparisons where comment counts
  differ.

The observed 14-slot review resolves to 3 differing comment-text pairs and 11
identical pairs. The original source reports do not provide a native operation
ID, so even a text difference does not prove that the two rows are the same
bank operation. Keep the affected observations in review until identity and
import policy are decided separately. A comment report cannot authorize a
spreadsheet write.
