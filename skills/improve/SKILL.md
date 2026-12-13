---
name: improve
description: Run a project's improvement loop from its own charter - scripts measure, a signal off its threshold opens one issue, each issue goes to the fixer, to a thread every few days or to the owner, and a change stays only if the same number improves. Use when writing or changing a repository's improvement charter, when a thread picks up an `improve` issue, or when wiring signals into a scheduled job.
---

# Improve

The repository's `CLAUDE.md` and the project instructions win where they differ.

Every project improves by the same loop. What "better" means differs per project, so it lives in that repository's charter: `improve` in `.claude/devkit.json`. This skill holds the loop; the charter holds the viewpoints.

## The charter

```json
"improve": {
  "goal": "One or two sentences: what good looks like here.",
  "signals": [
    {"id": "feeds-failing", "what": "A feed failed three runs in a row",
     "run": ["uv", "run", "python", "-m", "radar", "feed-streak"],
     "type": "broken", "route": "fixer", "kind": "ci-failure"}
  ],
  "auto": ["what a run may change without asking"],
  "owner_gated": ["what always goes to the owner"],
  "days_between_threads": 3
}
```

- A signal is a command with no model in it. Exit 0: quiet. Exit 1: it fires, and its output is the evidence. Any other exit is a broken reader and fails the job, so silence always means "nothing to improve".
- `type` is `broken` (a check failed), `outcome` (a result number is below its bar or fell) or `repeat` (the same correction or failure came twice).
- `route` is `fixer` (an `agent-task` issue for the Actions fixer; needs `kind`, and the kind in `agent_tasks.auto_merge_kinds` when the owner should not see the PR), `thread` (an `improve` issue for a thread) or `owner` (a `needs-owner` issue, shown on the status board). Prefer `fixer` whenever the fix stays outside the fixer's blocked paths: it needs nobody to start it. A `thread` issue shows on the status board; until the board starts such threads itself, the project's coordinator starts one when it sees the row.
- Only what a script can measure becomes a signal. A quality the owner judges by eye stays an owner correction; when the same correction comes twice, turn it into a check or a skill line, not a signal.
- Start with at most five signals. Each one must have fired on a planted fault before it merges.

## Running the signals

`python3 <devkit>/scripts/agent_task.py signals --repo <owner>/<repo>` runs every signal from the checkout's root and opens at most one issue per fired signal; an open issue for the same signal is left alone. Pass `--dispatch agent-task.yml` so a `fixer` issue starts the fixer. Add it as the last step of a scheduled job the repository already has. Do not add a scheduled workflow or a scheduled task for it (`rules/usage-ladder.md`: this is rung 1).

## The owner's repeated corrections

The owner should not have to ask twice. These came up again and again across projects; each has a home, and the scriptable ones become `repeat` signals in every charter that produces the matching output:

| Correction | Where it is caught |
| --- | --- |
| A report is not short, not conclusion first, has bare IDs or leaves a gap more research could close | `scripts/report_check.py` as a signal on any report a job writes (`--opens-with`, `--max-chars`, `--no-unknowns`); the `owner-report` skill for threads |
| A proposal without evidence, without a clear pick and its reason, or resting on facts from memory instead of current, dated sources | `report_check.py --proposal` on any proposal a job writes; the `owner-report` skill for threads |
| Usage too high, wasted or redone work, steps too heavy for the work | The weekly usage tally (`status-board`) runs `usage_tally.py waste` and opens an `improve` issue per finding in that project's repository; a project over its share holds its `outcome` issues |
| Owner steps not click by click | `owner-report` skill |
| Built before researching what exists | `rules/pstack-principles.md` |
| The built-in browser instead of the owner's Chrome; tabs left open | `rules/chrome-tabs.md` |
| Asking the owner what could be decided or done | `rules/pr-flow.md`, `owner-report` (at most one decision) |

When a correction outside this table comes a second time, add a row: a check if a script can see it, else a rule or skill line.

## Working an `improve` issue

1. One issue per thread, the oldest first, and at most one thread every `days_between_threads` days (default 3; the owner wants a fast loop, and only fired signals start one). When the latest usage tally shows this project over its weekly share, `outcome` issues wait for next week; `broken` ones go on.
2. Read the evidence, then write in the issue one change and the number that will judge it, with the date it will be read: the next run that can show a difference, usually within a few days. Size the steps to the work: no extra review seats for a small change.
3. Make that one change under `auto`. Anything under `owner_gated` becomes one owner question instead.
4. On the date, run the same signal. Better: keep the change and close the issue with the before and after numbers. Not better: revert it, say so in the issue, and close it with the label `improve-reverted`.
5. Two reverted tries on one signal mean the premise is wrong: the next issue for it goes to the owner with what was tried.

## Guard rails

- The fixer cannot edit `.claude/`, so it cannot loosen the signal that grades it. A thread changes a signal or its bar only in a PR that says why; loosening or removing an `owner_gated` line is an owner question.
- The issues are the record of what was tried. Keep no second ledger.
- A signal that never fired in 60 days, or never stops firing, is a proposal to tune the charter, not a result.
