# Review, 24 Dec 2026

Full report: project doc `claude/seneye-review-report.md`.

- `classifier_sample_labelled.csv` - 499 items (JONEPS, entity websites, plan items, donor notices) with the
  tier SenEye gave (`pred`) and a hand label (`gold`). Change a label if you disagree; it is the test set for fit.py.
- `top70_awarded_labelled.csv` - the 70 largest awarded in-scope tenders of 2025-26 as they stood before the fix,
  labelled Y (in scope) / N (not) / B (borderline).
- `tenders_reclassified_24dec.csv` - every 2025-26 tender whose tier changed with the new fit rules.
- `applied_fixes.diff` - all code changes made in the review.
