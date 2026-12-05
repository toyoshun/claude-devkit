---
name: status-board
description: Refresh the owner's cross-project status board (a claude.ai Dashboard artifact) from the project's threads, scheduled tasks and repositories, and send the morning or evening summary. Use when the board's scheduled refresh fires or a thread needs to add a row or an owner todo.
---

# Status board

The board is a private claude.ai page of the Dashboard type that shows every workstream, what only the owner can do, and how the scheduled tasks ran. The caller names a **board file** that holds the board's link, the project's thread-link format, the repositories to read, and the projects the owner stopped. Read it first.

## Rules

- Write the board only with the `ArtifactData` tool (load it with ToolSearch), in one `batch`, each write pinned with `if_version` from your own read. Never publish files to it and never change `files/`, `datasets/` or `dash/`.
- Read-only everywhere else: no commits, PRs, merges, comments or scheduled-task changes.
- Never write revenue, traffic, client names or secrets to the board.
- Follow the `unattended-run` skill (`../unattended-run/SKILL.md`) when run on a schedule.

## Data shape

| Collection | One document per | Fields |
| --- | --- | --- |
| `data/board/projects` | workstream (id = slug) | `order`, `name`, `status`, `now`, `done_recent`, `next`, `link`, `link_label` |
| `data/board/todos` | thing only the owner can do (id = slug) | `order`, `project`, `title`, `why`, `since` (ISO with the owner's offset), `link`, `done` |
| `data/board/runs` | scheduled task (id = slug) | `order`, `name`, `schedule`, `last_run`, `result`, `next_run` |
| `data/board/info/last` | one document | `at` (ISO with the owner's offset), `by` |

`status` is exactly one of these five; the board groups cards by it in this order, and any other value lands in an "unclassified" group. Take the first that fits:

| `status` | Meaning | Evidence |
| --- | --- | --- |
| `あなた待ち` | Cannot move without the owner | A `blocked` thread with an owner question, a PR or step waiting on the owner, or an open owner todo for it |
| `止まっている` | Broken or stalled | A run failed, CI is red, or no progress for 3 days when progress was expected |
| `進行中` | Being worked on right now | A thread for it is `working` now, or (for a workstream run from its own project) its repository merged a PR or got a commit in the last 24 hours. Nothing else counts |
| `稼働中` | Launched and running without hands-on work | A scheduled task delivers it, or it is live and watched, and nobody is working on it now |
| `待機` | Parked | Waits on a decision not yet asked, or on nothing |

When active work ends, move the row back to `稼働中` or `待機`. A workstream run from another project whose activity this run cannot see is `待機`, and `now` says so. Stopped projects stay off the board; one comes back only when its repository has a security problem to fix (status `あなた待ち` with a todo), and leaves again once fixed.

Text fields are one or two short sentences in the owner's language. `done_recent` starts with the date (`11/28：`). Links are `https://`.

## Steps

1. Read the board: `list` the three collections and `get` `data/board/info/last`.
2. Gather what changed since `info.at`:
   - `list_threads`: read the last message of each thread that changed; `blocked` threads usually hold an owner question.
   - `list_triggers`: each enabled task's last run and next run. A run whose thread ended `failed` counts as failed.
   - `list_prs`, and for each repository in the board file (attach with `add_repo`, access read): open PRs, PRs merged since `info.at`, open issues labelled for the owner.
   - The project's shared files folder, top level: a new folder is a candidate workstream.
3. Update:
   - Projects: pick `status` from the evidence, then rewrite `now`, `done_recent`, `next`, `link`. Add a row for a new workstream; delete the row of a project the owner stopped.
   - Todos: add each new owner question or owner-only step. For `done: true`, check the evidence (the answer in the thread, the merged PR, the follow-up thread) and delete it if confirmed; otherwise set `done` back to `false` and add what is missing to `why`. Delete a todo the owner clearly answered in a thread, ticked or not.
   - Runs: one row per enabled scheduled task in the project, this one included; delete rows of tasks that no longer exist.
   - `info/last`: `at` = now, `by` = `定期更新`.
4. Reply with the `owner-report` skill, then resolve the thread (leave it open only for a new urgent todo):
   - The first run of the owner's day (before noon in their time zone) covers the night, in at most 8 lines: what moved forward (with PR links), what is stuck (failed runs, red CI, work idle for 3 days), and what waits on the owner. Write "なし" for an empty part. End with the board link.
   - Any other run: at most 3 lines on what changed on the board (new todos, status changes), and the board link.
