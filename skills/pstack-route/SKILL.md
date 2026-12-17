---
name: pstack-route
description: Pick the pstack entry point (a poteto-mode playbook or a skill named in its table) for the kind of work, and the pstack skills to chain after it. Use at the start of a thread or task, when the kind of work changes, or when the Stop hook says the pstack chain is incomplete.
---

# pstack routing and chaining

pstack lives at `~/.claude/plugins/cache/cursor-plugins/pstack/<newest version>/` (below, `<pstack>`).
Most pstack skills cannot be called through the Skill tool. Read their files with the **Read tool** and follow them. The Stop hook (`<devkit>/scripts/pstack_usage.py`, where `<devkit>` is `~/.claude/skills/devkit`) records those reads, to show what was picked and to warn once, at the end of the turn, about a skipped ★ step.
Before the first pstack file you read in a thread, read `<pstack>/docs/harness/claude-code.md`. A thread whose entry is "No pstack" or a repository skill with no pstack chain reads neither.

If `<pstack>` does not exist, the session-start hook is installing it in the background (log: `~/.claude/pstack-install.log`). Work by the principles rule meanwhile, read the playbooks once they appear, and say in the checklist header that pstack was missing.

If the repository has `.claude/pstack-route.md`, read it first. Its rows win over the tables below. If the repository's `CLAUDE.md` (or the `AGENTS.md` it imports) defines its own workflow with stages or gates, that workflow wins: use pstack only for the steps it leaves open. Its merge policy wins where it is stricter than `rules/pr-flow.md`, never where it would merge with fewer checks. A `CLAUDE.md` that only names PR kinds the owner reads first (published articles, pages) has no workflow of its own: the full chain, `goal-check` included, still runs.

## 1. Pick the entry

Take the first row that matches, from the top. The last row catches everything else, so every task has an entry. A row marked ◆ is a Fable phase (see below). For a playbook, load the `poteto-mode-auto` skill, then read `<pstack>/skills/poteto-mode/playbooks/<name>.md`.

| Work | Entry |
| --- | --- |
| The owner names a pstack command, or asks for one in plain words (catch me up, say it plainly, check you understood, sharpen my request, what was I doing, which command) | That skill: `ketchup`, `bro`, `in-your-own-words`, `sharpen`, `recall`, `poteto-help`. The owner's list is the last section of `templates/project-instructions.md` |
| A question why something is the way it is (a design, a decision, a number, a rule) | `why`: answer from the record, cite it, mark inference as inference |
| A read-only check that takes minutes (look at settings or state, answer a question) | No pstack |
| A light change in one repository (`pstack_usage.py size` says `light`; the limits are in `rules/pr-flow.md`) | No pstack. Check the real result, then follow `rules/pr-flow.md`. Only the ◆ check below still applies. If the change grows past light, pick a row below; the hooks then ask for the chain |
| A scheduled run whose prompt points to a skill or a written runbook (such as `docs/routines.md`) | The skill or runbook, with `unattended-run` unless the run ends at its cheap exit. Write "Entry: runbook <file>". The chain rows apply only when the run changed something; a run with nothing to do reads no pstack file |
| Continue an earlier thread or branch | poteto-mode, `session-pickup`, then the work's own row of this table (any row, the No pstack rows included). A handoff does not carry its entry over: pick it again. Only gathering your own recent work: `recall` |
| Large work, work across several parts, or work that runs while the owner is away | `figure-it-out` and `show-me-your-work`. Its plan is a ◆ phase when the work is important or hard |
| Write a plan or an overall design, or review one (a second opinion from another vendor included), no implementation | ◆ poteto-mode, `multi-phase-plan` |
| Fix a bug | poteto-mode, `bug-fix`. Add `tdd` when a cheap test is possible |
| Add a feature or mechanism | poteto-mode, `feature` |
| Restructure without changing behavior | poteto-mode, `refactoring` |
| Write or change a skill, `CLAUDE.md`, or a runbook | poteto-mode, `authoring-a-skill`. ◆ for a skill |
| Several options that only building and comparing can settle | poteto-mode, `prototype`. Types and structure only: ◆ `architect` |
| Research to decide something, with no change to files: compare services or vendors, measure a market, check prices or rules | poteto-mode, `investigation`. When it ends in a plan or strategy, ◆ `multi-phase-plan` for that part |
| Investigate a cause or the current state | poteto-mode, `investigation` |
| Questions on how code works or where it lives | `how`. A plain explanation: `teach` |
| Watch a PR | poteto-mode, `babysit`. Landing a batch of green PRs: `shipping` |
| Anything else, and any task you cannot place in a row above or are unsure about | poteto-mode: `investigation` when no file will change, `feature` when one will |

A task skips pstack only through the first two rows (a scheduled run follows its own row), and each is a test, not a judgement. Read-only means the task writes nothing (no file, no PR, no setting) and ends within minutes. Light means the `size` command printed `light` for the one repository the task changes. A task that changes several repositories, puts a decision about money or production to the owner, or runs research for longer than that is in neither row. "It looks small", "it is only configuration" and "no row fits" are not reasons to skip: such a task takes the last row.

Write the chosen entry in the checklist header, for example "Entry: poteto-mode / feature". Name it in the first checklist; a header that says "choosing" does not count. For "No pstack", write which test passed and its result: "Entry: no pstack (read-only)" or "Entry: no pstack (light: 2 files, 12 changed lines)".

The entry is always a row of this table, of the repository's `.claude/pstack-route.md`, or of the workflow its `CLAUDE.md` sets, named by its playbook or skill. Never coin one (for example "standalone research", "planning").

The Stop hook checks the entry once per session. Only a playbook (other than `opening-a-pr`), an entry skill named in the table (such as `figure-it-out` or `how`), or a repository skill counts; `pstack-route` itself and the chain steps (`goal-check`, `unslop`, `no-comments`) do not. It asks when a change is not light, and when a session changed nothing but ran 15 or more tool calls of work (reads, searches, commands, subagents; thread messages, memory and checklists not counted), so a research thread needs its `investigation` entry too. A read-only check of a few minutes stays under that line.

### ◆ Fable phases

The owner's rule (`rules/thread-budget.md`): an important or hard plan, an overall design or its review, and a skill change run on Fable. If this thread already runs on Fable, do the phase yourself. If not, give the phase to one Fable subagent: Agent tool, `model: "fable"`, a brief with the goal, the owner's words and the files to read. It returns the plan, the design or the skill text; you build and check in this thread's model. When the phase is too large for one subagent, hand off to a new Fable thread and say so. Write "Fable: thread" or "Fable: subagent" after the entry in the checklist header. Only the ◆ phase goes to Fable, never the building or the checks after it. A small routine plan, or skill upkeep (a dated finding, a typo, a stale fact fixed by a scheduled run), is not a ◆ phase.

The Stop hook checks this at every size: after `multi-phase-plan` or `architect` was read, or a `SKILL.md` was edited, it asks once for a Fable review when no Fable model appears in the session or its subagents. For a case that is not a ◆ phase, answer it in one line and go on.

## 2. Chain after the work

When the entry's work is done, run each matching row from the top. The hook checks the rows marked ★, and only for a change that is not light. For such a change it also asks once for an entry when the session read none: the chain skills alone (`pstack-route`, `goal-check`, `owner-report`, `learn`, `no-comments`, `unslop`) do not count as one, and edits in more than one repository are never light (a repository and its worktrees count as one). If one is missing, the hook stops the turn once and names the file to read.

| When | Run |
| --- | --- |
| Before concluding an investigation | Search once in the opposite direction, because a settled conclusion pulls in only the sources that agree with it. Write one sentence: "If this conclusion were wrong, what source or data would exist?" Then look for it. Report what you found and what you did not find, next to the conclusion |
| You changed a tool that reads outside data (web pages, APIs, data files) | Run it on real data and confirm it finds what it should before calling it done. Before the run, read the real sample and write down what it should find, then compare item by item: a tool that finds some of the expected items can still miss the rest. "Found nothing" is also what a broken reader returns, like a smoke alarm that is silent because its battery is dead. Example: for a tool that finds dead links, plant one dead link and check that it shows up. When the code splits into paths (drafts and published, for example), push at least one item through each path |
| You created or changed a skill, rule, hook or check | Decide whether every repository could use it unchanged. If yes, move it to claude-devkit with a PR there (add the repository to the session if it is missing) and keep only a pointer here. If it depends on this repository, keep it here |
| Setting up or changing how AI seats review written output over several rounds (articles, scripts, docs), or a review keeps running past three rounds | `converging-review` (this plugin's `skills/converging-review/SKILL.md`), with the repository's own review skill naming its files |
| Before review, after changing code or a skill | ★`no-comments`. Add `blast-radius` when the change touches checks or hooks, however small |
| A global change (`size` says `global`) with a PR, or a ◆ plan before it is built | ★`interrogate`, reviewers from `rules/pstack-models.md`. It is the independent check `rules/pr-flow.md` asks for |
| The design is contested, or the change is large | `interrogate` |
| You wrote docs or prose | ★`unslop` (docs and PR text) |
| Opening a PR | Fill the repository's PR template. With no template, poteto-mode `opening-a-pr` |
| Before reporting a result to the owner | `goal-check` (this plugin's `skills/goal-check/SKILL.md`): a fresh agent checks the real result against the owner's own words. The goal gate requires it when a change is bigger than light, the session ran 15 or more work calls, or the plan has a judge check, unless every change stays inside the repository's `own_review` paths (`.claude/devkit.json`), and always when the plan has an eval check or excuses an ask as not a request. Until its verdict passes, resolving the thread and merging are denied. Separately, `plan` refuses a goal with no machine check (a cmd check such as a linter or test) |
| After opening a PR | Follow the PR-flow rule (`rules/pr-flow.md`). Read poteto-mode `babysit` only when CI or review comments take more than one round. The rule: merge on your own checks and green CI, for a change that reaches every project, add an independent check and say what changes everywhere, never wait for a GitHub review |
| The owner corrected the work, a review found a defect a later task would repeat, or a merge went wrong (a failed fix, CI that surprised you) | `learn` (this plugin's `skills/learn/SKILL.md`), right after the fix. It drops one-offs, finds repeats, and gives a kept lesson one home. |

The ★ checks live in `RULES` in `<devkit>/scripts/pstack_usage.py`, the entry check in its `ENTRY_RULE`, `BUSY_CALLS` and the sets of what counts as an entry, the ◆ check in its `FABLE_RULE`, and the size limits in its `LIGHT_MAX_*` and `FULL_PATHS`. The goal gate, which holds owner posts until they carry the status (it names the exact lines to add) and holds resolve and merge until each owner ask is checked, lives in `<devkit>/scripts/goal_gate.py`: `evaluate` decides the status and `checker_required` when `goal-check` is needed. When you add a row or change a limit, change this file, `rules/pr-flow.md` and the scripts together.

## 3. Records

The Stop hook writes one record file per session. Where the files go depends on the machine; the "Records" section of `<devkit>/README.md` says where. List them with:

```bash
python3 ~/.claude/skills/devkit/scripts/pstack_usage.py report
```
