---
name: status-board
description: Refresh the owner's cross-project status board (a claude.ai Dashboard artifact) from the project's threads, scheduled tasks and repositories, and send the morning or evening summary. Also adds up each project's weekly usage against the budget. Use when the board's scheduled refresh or the weekly usage tally fires, or a thread needs to add a row or an owner todo.
---

# Status board

The repository's `CLAUDE.md` and the project instructions win where they differ.

The board is a private claude.ai Dashboard page that shows every workstream, what only the owner can do, and how the scheduled tasks ran. The caller names a **board file** that holds the board's link, its collections and fields, the status values with the evidence for each, the text conventions, the repositories to read, and the projects the owner stopped. Read it first. If no board file is named, stop and say so.

## Rules

- Write the board only through its data store: the `ArtifactData` tool where offered, otherwise the claude-artifacts `db_list`, `db_get` and `db_write` tools (load them with ToolSearch). Pin each write to the version you read. Never publish files to the board and never change its `files/`, `datasets/` or `dash/`.
- Read-only everywhere else: no commits, PRs, merges, comments or scheduled-task changes.
- Never write revenue, traffic, client names or secrets to the board.
- On a schedule, follow the `unattended-run` skill (`../unattended-run/SKILL.md`). If the usage limit hits mid-run, write what you gathered, then stop.

## Steps

1. Read the board: list each collection the board file names and read the "last refreshed" document.
2. Gather what changed since the last refresh (the morning run looks back 24 hours instead, so the day's merges reach its reply):
   - `list_threads`: read the last message of each thread that changed; `blocked` threads usually hold an owner question.
   - `list_triggers`: each enabled task's last run and next run. A run whose thread ended `failed` counts as failed.
   - `list_prs`, and for each repository in the board file (attach with `add_repo`, access read): PRs opened, merged or still open, issues with new activity, and open issues labelled for the owner, including issues and PRs labelled `needs-owner` (an agent fix that could not merge on its own; the todo says why, from its last comment).
   - The project's shared files folder, top level: a new folder is a candidate workstream.
3. Update:
   - Workstreams: pick the status from the evidence rules in the board file, never from habit, then rewrite the text fields. Add a row for a new workstream; delete the row of a project the owner stopped.
   - Owner todos: add each new owner question or owner-only step. For a todo marked done, check the evidence (the answer in the thread, the merged PR, the follow-up thread) and delete it if confirmed; otherwise unmark it and add what is missing to its reason. Delete a todo the owner clearly answered in a thread, ticked or not, and name that answer in the reply.
   - Runs: one row per enabled scheduled task in the project, this one included; delete rows of tasks that no longer exist.
   - "Last refreshed": now, by the scheduled refresh.
4. Reply with the `owner-report` skill, then resolve the thread (leave it open only for a new urgent todo):
   - The first run of the owner's day (before noon in their time zone) covers the night, in at most 8 lines: what moved forward (with PR links), what is stuck (failed runs, red CI, work idle for 3 days), and what waits on the owner. End with the board link.
   - Any other run: at most 3 lines on what changed on the board (new todos, status changes) and the board link. If nothing changed, send no message.

## Weekly usage tally

Once a week each project adds up what its sessions cost and writes one row to the board, so the owner sees whether the week fits the budget in `rules/usage-ladder.md`. A project can list only its own threads, so every project writes its own row and the project that owns the board adds them up. The board file names the usage collection, the day, this project's name and slug, and whether this project owns the board. In a project with no board file, the task's prompt gives the board link and those values.

1. Collect with one Haiku subagent (Agent tool, `model: "haiku"`), so the session records never enter this thread. Its brief:
   - `list_threads` with `since` 14 days ago, every page. For each thread, `get_session` with the thread's id (`cse_` changed to `session_`): keep the title, `created_at`, `external_metadata.usage.cost_usd` and `parent_session_id`.
   - `get_session` for each distinct parent: those are the coordinators.
   - `list_triggers` for the names of the scheduled tasks.
   - Write one JSON line per session to a file: `{"title", "category", "cost_usd", "created_at"}`. `category` is `coordinator` for a parent; `recurring` for a thread a scheduled task started; `rd` for computer use or exploration with no deliverable yet; `build` for everything else.
   - Return only the line count and the sessions it could not read.
2. Append the board file's fixed estimates, if it has any (cost this project cannot list, such as check-ins that run in another channel), as lines dated inside the week.
3. Run `python3 <devkit>/scripts/usage_tally.py row --project <name> --slug <slug> --sessions <file>` and write the printed `data` to `<usage collection>/<id>` with `set`. A rerun writes the same document again.
4. Only in the project that owns the board, and a day after the others so their rows are in: list the usage collection, save the documents' data as a JSON array, run `usage_tally.py total --docs <file> --label <label from the board file>` and write the result the same way. Delete usage documents older than 12 weeks.
5. Report inside the refresh reply, or alone in a project with no refresh:
   - `over` empty: one line with the week's total against the budget.
   - `over` not empty: one line per category with its amount, its budget and its costliest session.
   - `over_two_weeks` not empty: one owner todo per category (id `usage-<category>`, skipped when it exists) that names the costliest sessions and the cut proposed, such as moving a job down the ladder or stopping a task.
   - A session that could not be read is named in one line, so a low total never hides a broken read.
6. If a thread stopped on the weekly limit during that week, say so with the week's total: that total is the real limit, and the budget in `rules/usage-ladder.md` and `scripts/usage_tally.py` should be scaled to it with a PR.
