---
name: status-board
description: Refresh the owner's cross-project status board (a claude.ai Dashboard artifact) from the project's threads, scheduled tasks and repositories, and send the morning or evening summary. Use when the board's scheduled refresh fires or a thread needs to add a row or an owner todo.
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
