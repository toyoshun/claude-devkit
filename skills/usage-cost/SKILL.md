---
name: usage-cost
description: Read before cutting the cost of threads, runs or reviews, or when setting or scaling a weekly usage budget: how to measure a session's cost and split it by stage, and what drives the cost of a thread.
---

# Measure usage cost

Before cutting cost, measure it. The repository's `CLAUDE.md` and the project instructions win where they differ.

## Measure a session

- In a claude.ai project, `get_session` (claude-code-remote) shows a session's model, effort and usage in its session context and metadata.
- `list_events` with `kinds=["result"]` (page with `limit=100`) gives cumulative cost per session. It is a floor: it can reset on restart.
- Those results also carry the full text of long reports, so have a subagent read them and return only the numbers.
- On the Mac, `claude -p "/usage"` prints the plan's 7-day usage split by skill, subagent, plugin and MCP server. It adds a recommendation for each pattern behind at least 10% of usage. It counts only that Mac's sessions, not cloud threads or claude.ai. In the cloud container Claude Code is not signed in, so there it shows no plan split.
- Split the cost by stage (planning, writing, review rounds, owner fixes, idle wake-ups), cut the largest share, then measure the next piece of work the same way.

## What drives a thread's cost

- Re-reads are most of the token use but not of the cost (2026-12, ten threads: 95% of tokens, 35% of dollars; cache writes about half, by subtraction): every model call re-reads the whole conversation from the cache, so thread length matters more than the size of any one answer.
- Idle wake-ups: a wake after more than an hour idle rewrites the whole context into the cache, so an old, long thread costs dollars per wake: about $2.10 at 300k tokens on Opus, twice in one 2026-12 thread, or $4.3 of its $15.6. The first call pays it, so handing off after the wake saves nothing. Handing off before the wait saves about $1.2 at 300k and little below 200k (estimate: a new thread writes up to 110k tokens of its own, plus the files it reads). It is safe only where a tool records the owner's approval against the exact version (`owner-approvals`); a repository with such a tool says so in its own playbook.
- Long subagent reports: a report returned in full stays in the main thread and is re-read on every later call. In one measurement, review reports of 10-17k characters each grew article threads from about 90k to 280k tokens. Have the subagent write the full result to a file and return only the verdict, the items to fix and the path.
- Effort: output and thinking were measured at 9-27% of a thread's cost, so higher or lower effort is not the lever; thread length, idle wake-ups and review rounds are.
- Model price: check Anthropic's current price list before picking a model for cost. On the 2026-12 list Sonnet costs half of Opus for input, cache and output alike.

## Set or scale a weekly budget

- Count list-price dollars per week, every project together, over the plan's limit week (reset to reset).
- Anthropic does not publish the plan's limit in dollars. Estimate it from measured weeks: a week that ran out on a plan bounds that plan's limit, and a plan sold with a multiple of another's allowance scales that bound.
- Hold the category budgets below the estimated limit and keep the rest as reserve for new work and for weeks that run over.
- A week that hits the limit shows the real figure; scale the budgets to it then. The budgets and their reasons live in the status board's board file, not in claude-devkit (`status-board` skill, "Weekly usage tally").
