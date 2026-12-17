# Keep threads short, and give each step its model

- One task per thread. When the task is done (its PRs merged, its deliverable accepted), resolve and stop. A different task goes to a new thread; in a project, ask the coordinator for one.
- Before a task ends, remove what it made and no longer needs: its worktrees, scratch and trial files, outputs, and the local branch of a merged PR. In a shared project folder, list a file that must outlast the thread in the folder's `.cleanup-keep`. Never delete what you did not make, nor a record that docs or memory name. `scripts/cleanup.py` sweeps the rest: the Mac daily at session start, and remote branches and shared folders where a repository's weekly job runs it.
- Finish a task in one sitting, and give new work to a fresh thread with a short handoff instead of reviving an idle one. A thread that waits on the owner's answer, CI or a review goes on when that arrives.
- Hand off instead of growing. After the third merged PR in one thread, or when the context-budget note appears, finish the step in progress and merge any open PR first (`pr-flow.md`), save lasting facts to memory, and write a handoff of at most 15 lines: goal, what is done, a blocked PR if one could not merge, next step, decisions and why. Continue in a fresh thread: in a project thread, write the handoff to `/mnt/project-files/handoffs/`, send its path with `message_coordinator` asking for a new thread (the coordinator passes it on as a `handoff:` line), then resolve this one.
- Keep tool output small, because it stays in context for every later call. Ask for only the fields you need (`gh api --jq`, `head`, `tail`, `grep`), read only the failing part of a CI log, read files by range, and give reads of large or many files to a subagent that returns the conclusion.
- When a subagent's full result is long (a review record, a source table, a scoring sheet), name a file path in its prompt: the subagent writes the full result there and returns only what the main thread acts on: the verdict, the items to fix, and the path.
- Make fewer calls: combine shell commands, and send independent calls together.
- A scheduled run starts in a fresh session each time and follows only its runbook. When there is nothing to do, it ends within three tool calls and reads no skill, playbook or file beyond what its runbook needs. Never point a schedule at an existing thread.
- Before cutting cost, measure it: the `usage-cost` skill says how.

## Who does each step

Split a task by step and give each step to the strongest model that fits it, not the cheapest; keep Fable and Opus off steps a lesser model does as well. The table says who does a step when the task needs it; it adds no step. Size the steps to the work: a small task skips the second opinion and the collecting. A step that another vendor does leaves the thread through a script, so its reading never enters the thread's context.

| Step | Who | How |
| --- | --- | --- |
| Hard thinking that later work is built on: an important or hard plan, creating or reviewing an overall design, creating or changing a skill | Fable (`claude-fable-5-2`) | A thread that is mostly such a phase starts on Fable with `[fable-plan-only]` in its instructions; otherwise a Fable subagent takes the phase (`pstack-route` says how). Not such a phase: a small routine plan, skill upkeep (a dated finding, a typo, a stale fact fixed by a scheduled run), research, rule or script changes, builds, measuring |
| A second opinion from another vendor: only on a large or important plan or design, once | Gemini 4 Carbon in the cloud; Codex where the local `codex` command exists (the Mac) | `scripts/gemini_run.py review --tag <plan>` (it refuses a second review of one plan), or the `codex:codex-rescue` subagent. Claude decides which points to take. This is the only paid Gemini API call; any other Gemini model runs on the owner's AI Pro subscription, never the API |
| Collecting for research: web search, many pages, PDFs, logs | A Haiku subagent | Claude writes the questions, checks the cited facts that carry the conclusion, and writes it |
| Implementing a settled spec | Codex (GPT Astra) where the project instructions allow it, otherwise Opus | Claude writes the spec and acceptance checks in an issue labeled `codex` (a marker only: the label starts nothing). The owner, or Claude through the owner's Chrome, starts it on chatgpt.com in Codex mode with the repository's Codex cloud environment and the issue text (no environment yet: ask the owner to create one). Codex opens a PR. Claude reviews the diff |
| Judging, everyday planning, reader-facing writing, review, research conclusions, fixing what the owner pointed out | Opus, medium effort | |
| Routine: follows a runbook, writes no text for readers, makes no judgement, and a test, check or CI catches a failure (post-release checks, a link-only change, merging a green PR whose `pr-flow.md` checks are done, rebuilding a page from a script) | Sonnet, medium effort; rung 1 or 2 of `usage-ladder.md` when it repeats | Inside an Opus thread these steps (running scripts, renders and checks, waiting on CI, replaying a click file) go to a Sonnet or Haiku subagent |

- Whoever starts or hands off a thread picks its model by the thread's hardest step, not by its title, and names model and effort. Fable is the exception: one Fable phase does not put the whole thread on Fable.
- Nothing outside the first row runs on Fable: it has the tightest usage limit. The models and effort of pstack's own subagent roles (arena, interrogate and the rest) stay in `pstack-models.md`.
- A routine thread that meets a judgement (a source vanished, so text must change) hands off to a new Opus thread instead of deciding.
- When `gemini_run.py` fails, go on without it.
