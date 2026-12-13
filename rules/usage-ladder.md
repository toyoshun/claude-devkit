# The subscription is the workshop, not the production line

The owner is on the top Claude plan, and every project shares its weekly limit. No bigger plan exists, so new businesses must not grow that usage. Threads are for building, judging and R&D with the owner. Work that repeats leaves the threads. Where a repository's `CLAUDE.md` or the project instructions differ, they win.

## Repeating work goes down the ladder

A job that runs daily or more often does not run as a thread. Take the first rung that can do it:

1. A script with no model (cron, GitHub Actions inside the free tier).
2. A script that makes one narrow API call: Haiku first, Sonnet only when Haiku fails a real test, batch when the result can wait, prompt caching for repeated context.
3. A Managed Agent (`scripts/managed_agent_run.py`) when the job needs tools over several steps.
4. A thread only for the part nothing lower can do, such as posting the reply in a project thread. The lower rungs collect and decide; the thread posts and exits. Its runbook says why it is a thread.

- Narrow a job before moving it. A thread's work sent to the API unchanged costs many times more than the subscription did.
- An existing daily thread job keeps running and moves down when it is next changed, the costliest first.
- Before creating a scheduled task, say which rung it is on and why not the one above.

## Weekly budget

List-price dollars per week, all projects together, counted over the plan's limit week (reset to reset). Anthropic does not publish the limit in dollars. $500 is a cautious guess from the weeks the smaller plan ran out, and $150 of it stays in reserve. A week that hits the limit shows the real figure; scale the table to it then.

| Category | Budget | Unit rule |
| --- | --- | --- |
| R&D: computer use, exploration with no deliverable yet | $100 | One question per thread. Computer use runs in short fresh sittings that hold only the step list, with half-size screenshots, and hands off by 200k context |
| Building and judging | $180 | One task per thread (`thread-budget.md`) |
| Recurring: scheduled runs, check-ins | $35 | A run with nothing to do costs nothing: rung 1 decides whether to wake a thread |
| Coordinators | $35 | Route only: no research, no file reading beyond memory |

Each project tallies its last week on the owner's status board (`status-board` skill, "Weekly usage tally"). When the latest tally shows a category over budget, a coordinator starting more of it says so in one line and starts the smallest version of the work. Work the owner asked for is never held back or asked about twice; R&D that Claude proposed itself waits for the next week. Two weeks over in a row puts one todo on the board that names the costliest threads and the cut proposed. The budget never stops, disables or deletes a running task by itself.

## A business pays for itself

- Anything that serves customers uses an API key from its first day, never the subscription (Anthropic's terms).
- Each business has its own Console workspace with a monthly spend cap (`api-keys.md` for the keys).
- A business with revenue keeps its AI cost within 20% of that revenue. Before revenue it shares the subscription and the plan's included API credit.
