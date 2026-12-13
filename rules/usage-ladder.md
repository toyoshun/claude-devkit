# The subscription is the workshop, not the production line

The owner is on the top Claude plan, and every project shares its weekly limit. No bigger plan exists, so new businesses must not grow that usage. Threads are for building, judging and R&D with the owner. Work that repeats leaves the threads. Where a repository's `CLAUDE.md` or the project instructions differ, they win.

## Repeating work goes down the ladder

A job that runs daily or more often does not run as a thread. Take the first rung that can do it:

1. A script with no model (cron, GitHub Actions inside the free tier).
2. A script that makes one narrow API call: Haiku first, Sonnet only when Haiku fails a real test, batch when the result can wait, prompt caching for repeated context. The digest workflow in the owner's private tech-radar repository (`docs/digest-workflow.md`) is a working example: a GitHub Actions job, a model per step, and no stored key.
3. A Managed Agent (`scripts/managed_agent_run.py`) when the job needs tools over several steps.
4. A thread only for the part nothing lower can do, such as posting the reply in a project thread. The lower rungs collect and decide; the thread posts and exits. Its runbook says why it is a thread.

- Narrow a job before moving it. A thread's work sent to the API unchanged costs many times more than the subscription did.
- An existing daily thread job keeps running and moves down when it is next changed, the costliest first.
- Before creating a scheduled task, say which rung it is on and why not the one above.

## Split the work by step

Give each step of a task to the strongest model that fits it, not the cheapest, and keep Fable and Opus off steps a lesser model does as well. A step that another vendor does well leaves the thread through a script, so its reading never enters the thread's context.

The table says who does a step when the task needs it; it adds no step. Size the steps to the work: a small task skips the second opinion and the collecting, and a second opinion from another vendor is for a large or important plan or design, or where a repository's own review asks for one.

| Step | Who | How |
| --- | --- | --- |
| A heavy plan, an overall design, a skill | Fable | `thread-budget.md` |
| A second opinion from another vendor: on a plan or design, or on written output such as an article's facts against its facts memo | Gemini 4 Carbon in the cloud; Codex where the local `codex` command exists (the Mac) | `scripts/gemini_run.py review`, or the `codex:codex-rescue` subagent. Claude decides which points to take |
| Collecting for research: web search, many pages, PDFs, logs | Gemini Deep Research or Carbon; a Haiku subagent for a short lookup | `scripts/gemini_run.py research` or `read`. Claude writes the questions, checks the cited facts that carry the conclusion, and writes it. Use Deep Research to collect sources for dated facts such as prices and rules, and ask a question that could also prove the expected answer wrong. Take its sources, never its verdict: in a test on 2026-12-13 it missed most key facts and twice reached the opposite conclusion |
| Implementing a settled spec | Codex (GPT Astra) where the project instructions allow it, otherwise Opus | Claude writes the spec and acceptance checks in an issue labeled `codex` (a marker only: the label starts nothing). The owner, or Claude through the owner's Chrome, starts the task on chatgpt.com in Codex mode with the repository's Codex cloud environment selected and the issue text pasted. A repository without a Codex cloud environment (on 2026-12-13 only claude-devkit, tech-radar and music-lab had one) asks the owner to create one first. Codex opens a PR. Claude reviews the diff |
| Judging, reader-facing writing, review, the owner's fixes | Opus | |
| Runbook steps a check catches | Sonnet, or rung 1 or 2 when it repeats | |

When `gemini_run.py` fails (no key, no credit), it says so and the thread goes on without it. Every call, failed ones too, leaves one line in its usage log; pass `--tag` with what the call is for (such as `"A27 plan"`) so the cost can be added up per piece of work.

## Weekly budget

List-price dollars per week, every project together, counted over the plan's limit week (reset to reset). Anthropic does not publish the limit in dollars. Measured across all projects on 2026-12-13, a week used at least $1,360, and the smaller plan ran out two weeks in a row at about $1,000. The current plan is sold with twice that weekly allowance, so about $2,000. The table holds $800, the owner's 2026-12-13 target of cutting use to about 60%; the rest is reserve for new businesses and for weeks that run over. A week that hits the limit shows the real figure; scale the table to it then.

| Category | Budget | Unit rule |
| --- | --- | --- |
| Computer use | $100 | Short fresh sittings that hold only the step list, with half-size screenshots; hand off by 200k context |
| Research | $100 | One question per thread, on Opus, never Fable. Collecting goes to Gemini (above) |
| Code, PRs and content | $370 | One task per thread (`thread-budget.md`) |
| Planning, design, skills | $100 | Fable, one plan per thread |
| Scheduled runs and check-ins | $30 | A run with nothing to do costs nothing: rung 1 decides whether to wake a thread |
| Coordinators | $100 | Route only: no research, no file reading beyond memory |

Each project also has its own weekly share, kept in the status board's board file because it names the projects. The board's weekly tally covers every project in one run (`status-board` skill, "Weekly usage tally"). The tally puts a project that is over its share on the board as an owner todo. When the latest tally shows a category over budget, a coordinator starting more of it says so in one line and starts the smallest version of the work. Work the owner asked for is never held back or asked about twice; Research or computer use that Claude proposed itself waits for the next week. Two weeks over in a row puts one todo on the board that names the costliest threads and the cut proposed. The budget never stops, disables or deletes a running task by itself.

## A business pays for itself

- Anything that serves customers uses an API key from its first day, never the subscription (Anthropic's terms).
- Each business has its own Console workspace with a monthly spend cap (`api-keys.md` for the keys).
- A business with revenue keeps its AI cost within 20% of that revenue. Before revenue it shares the subscription and the plan's included API credit.
