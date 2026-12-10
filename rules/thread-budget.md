# Keep threads and runs short

Every model call re-reads the whole conversation from the cache, so a tool call late in a long thread costs several times one early on. These re-reads are most of the token use, so the length of a thread matters more than the size of any one answer.

The repository's `CLAUDE.md` and the project instructions win where they differ, for every section below.

- One task per thread. A project coordinator starts a new thread for each new task and never routes a new task into an existing thread. When the task is done (its PRs merged, its deliverable accepted), resolve and stop. A different task goes to a new thread; in a project, ask the coordinator for one.
- Hand off instead of growing. After the third merged PR in one thread, or when the context-budget note appears, finish the step in progress and merge any open PR first (`pr-flow.md`), save lasting facts to memory, and write a handoff of at most 15 lines: goal, what is done, a blocked PR if one could not merge, next step, decisions and why. Continue in a fresh thread: in a project thread, send it with `message_coordinator` asking for a new thread, then resolve this one.
- Keep tool output small, because it stays in context for every later call. Ask for only the fields you need (`gh api --jq`, `head`, `tail`, `grep`), read only the failing part of a CI log, read files by range, and give reads of large or many files to a subagent that returns the conclusion.
- When a subagent's full result is long (a review record, a source table, a scoring sheet), name a file path in its prompt: the subagent writes the full result there and returns only what the main thread acts on: the verdict, the items to fix, and the path. A report returned in full stays in the main thread and is re-read on every later call (measured 2026-12-05: 10-17k-character review reports grew article threads from 90k to 280k tokens).
- Make fewer calls: combine shell commands, and send independent calls together.
- A scheduled run starts in a fresh session each time and follows only its runbook. When there is nothing to do, it ends within three tool calls and reads no skill, playbook or file beyond what its runbook needs. Never point a schedule at an existing thread.

## Model and effort for a thread

Whoever starts a thread (a project coordinator, or a session that hands off) picks its model by the thread's hardest step, not by its title. Fable is the exception: one Fable phase does not put the whole thread on Fable. This is the thread's own model; the models and effort of pstack's subagent roles stay in `pstack-models.md`.

- Routine: follows a runbook, writes no text for readers, makes no judgement, and a test, check or CI catches a failure. Examples: post-release checks, a link-only change, merging a green PR whose `pr-flow.md` checks are already done, rebuilding a page from a script. Use Sonnet at medium effort: on Anthropic's price list (2026-12) it costs half of Opus for input, cache and output alike.
- Hard thinking that later work is built on: an important or hard plan, creating or reviewing an overall design, creating or changing a skill. Use Fable (`claude-fable-5-2`). The owner named it for these phases (2026-12-10), which is the case pstack's poteto-mode allows Fable outside a panel. A thread that is mostly such a phase starts on Fable. A thread that meets one on the way gives that phase to a Fable subagent (Agent tool, `model: "fable"`), which returns the plan, design or skill text, and goes on in its own model. Nothing else runs on Fable: it has the tightest usage limit, so building, checks and routine work stay on the models below. The `◆` rows in `pstack-route` mark these phases, and the Stop hook asks once for a Fable review when one ran with no Fable model.
- Everything else (everyday planning, reader-facing writing, review, research, fixing what the owner pointed out): Opus at medium effort.
- A routine thread that meets a judgement (a source vanished, so text must change) hands off to a new Opus thread instead of deciding.
- Higher effort is not the lever for cost: output and thinking were 9-27% of a thread's cost when measured; cache reads and writes were the rest. Thread length, idle wake-ups and review rounds are the levers. No measurement showed higher effort cutting review rounds either.
- In a claude.ai project, set them when the thread starts (`switch_model`, `set_effort_level` where the tools exist), or name them in the request to the coordinator.

## Measure cost

Before cutting cost, measure it. In a claude.ai project, `get_session` (claude-code-remote) shows a session's model, effort and usage in its session context and metadata; `list_events` with `kinds=["result"]` (page with `limit=100`) gives cumulative cost per session (a floor: it can reset on restart). Those results also carry the full text of long reports, so have a subagent read them and return only the numbers. Split the cost by stage (planning, writing, review rounds, owner fixes, idle wake-ups), cut the largest share, then measure the next piece of work the same way. A wake after more than an hour idle rewrites the whole context into the cache, so an old, long thread costs dollars per wake: resolve threads when their work ends.
