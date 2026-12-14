# The subscription is the workshop, not the production line

Every project shares one weekly limit on the owner's Claude plan, and no bigger plan exists, so new businesses must not grow that usage. Threads are for building, judging and R&D with the owner. Work that repeats leaves the threads. Where a repository's `CLAUDE.md` or the project instructions differ, they win.

## Repeating work goes down the ladder

A job that runs daily or more often does not run as a thread. Take the first rung that can do it:

1. A script with no model (cron, GitHub Actions inside the free tier).
2. A script that makes one narrow API call: Haiku first, Sonnet only when Haiku fails a real test, batch when the result can wait, prompt caching for repeated context. The shape that works: a GitHub Actions job, a model per step, and no stored key (Workload Identity Federation).
3. A Managed Agent (`scripts/managed_agent_run.py`) when the job needs tools over several steps.
4. A thread only for the part nothing lower can do, such as posting the reply in a project thread. The lower rungs collect and decide; the thread posts and exits. Its runbook says why it is a thread.

- Narrow a job before moving it. A thread's work sent to the API unchanged costs many times more than the subscription did.
- An existing daily thread job keeps running and moves down when it is next changed, the costliest first.
- Before creating a scheduled task, say which rung it is on and why not the one above.

Which model does each step of a task: the table in `thread-budget.md`.

## Weekly budget

The weekly budget, per category and per project in list-price dollars, lives in the status board's board file, not in this repository, because it names the owner's projects. The board's weekly tally checks it (`status-board` skill, "Weekly usage tally") and puts a project over its share, or a category over budget two weeks in a row, on the board as an owner todo.

- When the latest tally shows a category over budget, a coordinator starting more of it says so in one line and starts the smallest version of the work.
- Work the owner asked for is never held back or asked about twice. Research or computer use that Claude proposed itself waits for the next week.
- The budget never stops, disables or deletes a running task by itself.
- Computer use: short fresh sittings that hold only the step list, with half-size screenshots; hand off by 200k context.
- Research: one question per thread, on Opus, never Fable.
- Scheduled runs: a run with nothing to do costs nothing, so rung 1 decides whether to wake a thread.
- Coordinators route only: no research, no file reading beyond memory.

## A business pays for itself

- Anything that serves customers uses an API key from its first day, never the subscription (Anthropic's terms).
- Each business has its own Console workspace with a monthly spend cap (the `api-keys` skill for the keys).
- A business with revenue keeps its AI cost within 20% of that revenue. Before revenue it shares the subscription and the plan's included API credit.
