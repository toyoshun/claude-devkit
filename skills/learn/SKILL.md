---
name: learn
description: After the owner corrects the work or a review finding needed a fix, decide whether the lesson is kept at all, then give a kept one a single home at the narrowest scope and in the strongest form that fits, so the owner never says it twice and the rules do not grow into debt. Use right after fixing an owner correction, a review defect a later task would repeat, or a merge that went wrong, before the final report.
---

# Learn

The repository's `CLAUDE.md` and the project instructions win where they differ.

A correction fixed only in the work at hand comes back in the next thread. A correction written down every time buries the rules that matter, because every session reads every always-loaded line. So most lessons are dropped, and a kept one sharpens or replaces text more often than it adds any. Adapted from pstack's `correct` and `reflect` and from Every's `ce-compound`.

## 1. Keep it?

Fix what was pointed out first. Then keep the lesson only when every answer is yes:

- A later session on a different task would make the same mistake without it. A taste call about this one piece, a fact about this task, or a mistake the fix itself made impossible is not a lesson.
- It comes from the owner, or from a review finding that was a real defect. A reviewer's preference is not a lesson.
- It will still be true in six months. Versions, counts and ids drift.

Drop everything else and write nothing.

## 2. Was it said before?

Search before writing: the ledger (below), the repository's `CLAUDE.md` and skills, and the devkit homes (below).

| Found | Then |
| --- | --- |
| Written, and this session broke it | A repeat. Text did not hold, so more text will not. Move it up the forms in step 3. Never add a second line that says the same thing louder |
| Written, but vague or where the work never loads it | Fix or move that line. Add nothing |
| Not written | New. Go on |

## 3. One home

Scope: the narrowest that covers the lesson.

| The lesson is about | Home |
| --- | --- |
| One kind of work in this repository that has a skill | That skill, by its own upkeep rule (for example dated findings) |
| This repository, whatever the work | A check in the repository, else its `CLAUDE.md` |
| How the owner wants this project run, outside any repository | The ledger line alone |
| How Claude works in any project (reports, questions, browsing, usage, PR flow) | claude-devkit, through a PR that follows `rules/pr-flow.md`: the rule or skill that covers that area ("Devkit homes" lists the known ones) |

Form: the strongest that fits.

1. Make the mistake impossible: delete the old way, keep one source of truth.
2. A check whose message names the fix: a lint, a test, a `report_check.py` option, a hook, a `repeat` signal in the repository's `improve` charter. Prove it fails on the real past mistake.
3. A line in the skill the work loads.
4. A line in always-loaded text (`CLAUDE.md`, `rules/`). Last, and only for judgment calls.

A new lesson may start at form 3 or 4. A repeat moves to form 1 or 2. When no script can see it: a line in a skill the work did not load moves to where the work loads it; a line already in always-loaded text is sharpened in place (name the trigger and the action) and never moved out. Either way, tell the owner it has repeated and only text holds it.

## 4. Write it without adding debt

- Edit or merge an existing line before adding one. State the behavior, not the incident.
- One home. Any other place gets at most a pointer.
- A line added to always-loaded text pays for itself: in the same change, merge two lines there that say the same thing, or remove one that a check now enforces. Never, Always and must lines, and safety, merge and stop-and-ask rules, keep their meaning: they are merged or handed to a check, never dropped or weakened.
- When a check takes over a rule, delete the rule's prose in the same change, and update which script holds which rule in the README's `rules/` row.

## The ledger

`lessons.md` in project memory holds one line per kept lesson, so a later session can tell a repeat from a first time:

```
- 2026-12-13 owner: report listed bare IDs -> devkit scripts/report_check.py (check)
- 2026-12-14 review: PR merged without running the repository's checks -> CLAUDE.md | again 2026-12-20 -> CI job (check)
```

Keep it under 3 KB. When it is full, remove lines whose home is a check: the check remembers. A session with no project memory skips the ledger; the home is the record. An unattended run writes only the ledger line and leaves the home to the next attended thread.

Findings from multi-round review of written output go to the `converging-review` ledger instead, which promotes them by count.

## Devkit homes

Corrections the owner gave again and again across projects, and what holds each. Add a row when a correction about how Claude works repeats and fits none; drop a row once its mistake cannot happen.

| Correction | Held by |
| --- | --- |
| A report is not short, not conclusion first, has bare IDs or leaves a gap more research could close | `scripts/report_check.py` as a signal on any report a job writes (`--opens-with`, `--max-chars`, `--no-unknowns`); the `owner-report` skill for threads |
| A proposal without evidence, without a clear pick and its reason, or resting on facts from memory instead of current, dated sources | `scripts/research_gate.py` holds the message in every session; `report_check.py --proposal` on any proposal a job writes |
| Usage too high, wasted or redone work, steps too heavy for the work | The weekly usage tally (`status-board`) runs `usage_tally.py waste` and opens an `improve` issue per finding in that project's repository |
| Owner steps not click by click | `owner-report` skill |
| Started work, or asked the owner to pay or sign up, with no information gathered first | `scripts/research_gate.py` (hook): holds the first step toward any deliverable once, and a request to pay until a lookup and a source link exist |
| Claude's proposal stored or passed on as the owner's decision; work started from the surface of the owner's words | `scripts/owner_words.py` (hook) denies a line citing an owner message unless it quotes that message's words; `owner_words.py audit` counts uncited owner claims; the goal gate's plan needs a `grounding` entry per ask (messages before it and sources, read this session) |
| The built-in browser instead of the owner's Chrome; tabs left open | `rules/chrome-tabs.md` |
| Asking the owner what could be decided or done | `rules/pr-flow.md`, `owner-report` (at most one decision) |
| Rules added without vetting, or the same correction written twice | This skill; `tests/test_rules_budget.py` caps the always-loaded rules |

## Report

One line in the final report, in plain words: what will be different next time and what holds it. For a repeat, say that it repeated and what form it has now. A dropped lesson gets no line.
