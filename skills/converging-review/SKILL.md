---
name: converging-review
description: Run AI review of written output (articles, scripts, docs, specs) so rounds end. Facts memo before writing, a closed yes/no rulebook, diff-only re-checks, a findings ledger that turns repeats into rules. Use when setting up or running multi-round review by AI seats.
---

# Converging review

AI reviewers asked to "find problems" never run out: each full read of unchanged text finds new small points, and later rounds critique the fixes earlier rounds asked for. In one project, articles took 9 to 24 review rounds, reviewers raised 85 findings against the owner's 6, and 57% of late wording findings matched no written rule. The steps below make a round end. They are generic; the repository's own skill names the files (where the memo, rulebook, ledger and review records live).

The repository's `CLAUDE.md`, the project instructions and the repository's own review skill win where they differ.

## 1. Facts memo before the body

Before anything is written, put each fact the piece will state in a numbered memo row: the source's words quoted verbatim, the conditions and limits that come with them, and the URL. One reviewer from another model family checks the memo against the sources once. The body then cites the row number on every fact sentence, and a script flags fact-looking sentences (digits, "according to") with no row and numbers that are not in the cited row.

Why: without the memo, reviewers read the sources closely only after the body exists, and condition-level errors keep surfacing one round at a time.

## 2. Seats in one round, records in files

- Run the seats in parallel in one round: two Claude seats, plus one seat from another vendor when one is reachable: Codex where the local `codex` command exists (the Mac, see `rules/pstack-codex.md`), otherwise Gemini 4 Carbon through `scripts/gemini_run.py review` with the piece as the first `--file`, the facts memo and rulebook as further files, a `--focus` that says what this seat checks, and a `--tag` naming the piece and round, so its cost shows in the usage log. Handle all results together. Never add the other-vendor seat as an extra step before or after the owner.
- Each seat writes its full record to a file named in its prompt and returns only its verdict and the items that block. A record returned in full stays in the main thread and is re-read on every later call (`rules/thread-budget.md`).
- A seat quotes the sentence it means verbatim, so the main thread and the owner can find it. Seats write no replacement text: a rewrite written by one round gets critiqued by the next.

## 3. What blocks

Write the rules a reviewer may block on as a closed, numbered list of yes/no questions (the rulebook), with a version number. Freeze the version each piece is reviewed against, so adding a rule never reopens finished work.

| Finding | Effect |
| --- | --- |
| A fact differs from its source, or says more than the memo | Blocks, in every round |
| Cites a rule number and says what the reader would get wrong | Blocks |
| Matches no rule, but two seats quote the same sentence | Blocks |
| Matches no rule, one seat | Logged, does not block |
| A preference ("would read better") | Ledger only |

The owner's corrections become rulebook rows (bump the version), not free-text advice. Do not cap rounds by count: a cap stops fact fixes too and hides why rounds ran long.

## 4. Re-checks see only the diff

Only the first round reads the whole piece. From round 2, a seat gets the diff since the last round, its own previous record, and the blocking items it raised. New blocking findings are allowed only on changed sentences, or on any sentence that states a fact beyond the memo. Commit each round so the diff exists. Keep a short decisions file (what was settled and why); a finding that would undo a recorded decision is rejected, except a factual error. Re-call only the seats that raised a blocking item, plus the other-vendor seat.

## 5. Findings ledger

Append every finding (owner and reviewer, with group and weight) to a ledger the tooling can count. When the same logged item recurs in two or more pieces, promote it: a rulebook row, or a lint check when a script can see it (`rules/pstack-principles.md`: encode lessons in structure). A report that lists groups to promote keeps the loop running without anyone remembering to.

## 6. Two writers and a blind judge (optional)

For new long pieces, two models from different families write the body separately from the same plan and memo. A third model that wrote neither scores both, unnamed, section by section, quoting the evidence before each score. The main thread picks the higher-scoring base, moves one or two better parts from the other in the base's own voice, and records who wrote, who judged and the scores. Models score their own and same-vendor text higher; a judge that wrote neither, reasoning before scoring, reduces that.

This step is unmeasured: drop it if the second writer does not cut later findings.

## 7. Measure before keeping a change

Count rounds, reviewer versus owner findings, and the thread's cost (`rules/thread-budget.md`, "Measure cost") on the next one or two pieces under a new step, and compare with the pieces before it. Keep the step only if the numbers moved.

## Sources

- LLM judges vary run to run even at temperature 0: Lau 2026, https://arxiv.org/abs/2603.04417. Self-refinement gains flatten after the first few rounds: Madaan et al. 2023, https://arxiv.org/abs/2303.17651.
- Yes/no checklists raise agreement between judges and with people: Lee et al. 2025 (CheckEval), https://arxiv.org/abs/2403.18771; Cook et al. 2024 (TICK), https://arxiv.org/abs/2410.03608. Ad-hoc checklists do not: Furuhashi et al. 2025, https://arxiv.org/abs/2508.15218.
- The style guide is the final word and the rest is a nit: Google, The Standard of Code Review, https://google.github.io/eng-practices/review/reviewer/standard.html.
- Self-preference in LLM judges: Spiliopoulou et al. 2025, https://arxiv.org/abs/2508.06709; Ansari et al. 2026, https://arxiv.org/abs/2611.18616; reasoning first reduces it: Chen et al. 2025, https://arxiv.org/abs/2504.03846.
