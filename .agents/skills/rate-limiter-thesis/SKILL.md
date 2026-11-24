---
name: rate-limiter-thesis
description: Updates the distributed rate limiter thesis, Vietnamese midterm report, and defense evidence. Use for progress summaries, explaining achievements, checking thesis claims, or exporting a thesis draft.
allowed-tools: Read Edit Bash
---

# Rate limiter thesis

1. For a thesis claim, start with `docs/thesis/ch5_evaluation.md`, `docs/thesis/ch6_conclusion.md`, or `docs/thesis/defense_numbers.md`. Check the underlying dated record in `docs/thesis/evidence/` and newer notes about limitations before quoting a figure. Keep the test environment, sample size, units, and assumptions beside the result.
2. For progress, use `docs/ROADMAP.md` and the actual evaluation records. The roadmap tracks completed work, while `docs/THESIS_PLAN.md` gives the original schedule. Treat midterm completion percentages as estimates of the thesis workload. For each achievement, explain the practical problem, the observed result, and the conditions under which it holds.
3. Put requested Vietnamese guides or progress notes in `docs/`. Preserve the existing layout and signature fields when editing a specific midterm DOCX. The full thesis is authored in the Markdown chapters under `docs/thesis/`. For a requested export, check `docs/thesis/build.sh` for the Pandoc reference template and Word/PDF dependencies.
