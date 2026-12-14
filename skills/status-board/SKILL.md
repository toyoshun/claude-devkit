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

Once a week the project that owns the board adds up what every project's sessions cost and writes one row per project plus a total, so the owner sees whether the week fits the budget (`rules/usage-ladder.md` says how the budget is applied). The week is the plan's limit week: from one weekly reset to the next. One run covers every project, so no other project needs a task of its own. The board file names the usage and state collections, the reset weekday and the time zone, this project's name and slug, the other projects with their slugs and repositories, the weekly budget per category, each project's weekly share, and the label of the total. A project that does not own the board runs no tally: if a tally task fires there, write nothing, say so in one line and propose deleting the task.

A session's cost can be read from any project once its id is known (`get_session`), but only this project's threads can be listed. The other projects' sessions are found through the ids their commits and pull requests carry, plus those sessions' coordinators. A thread that left no commit or pull request is not found, and sessions run on the owner's own computer are not recorded at all, so the other projects' rows are floors and are marked partial.

Run it on the first run after the reset.

1. Find the other projects' session ids without a model: `python3 <devkit>/scripts/usage_tally.py ids --repos <every repository in the board file> --since <35 days ago, ISO with a UTC offset>`, saved to a file. Attach a repository read-only first when the session lacks it. A repository under `failed` is named in the reply.
2. Collect with one Haiku subagent (Agent tool, `model: "haiku"`), so the session records never enter this thread. Its brief:
   - This project: `list_threads` with `since` 28 days ago, every page. For each thread, `get_session` with the thread's id (`cse_` changed to `session_`).
   - Other projects: `get_session` for every id in the file from step 1 that is not one of this project's threads.
   - From each record keep the id, the title, `created_at`, `external_metadata.usage.cost_usd`, `parent_session_id`, the model and the repository names under `session_context.sources`. Then `get_session` for each distinct parent not yet read, and for its parent in turn. A coordinator is a session titled `Project coordinator ("<project name>")`; a parent with another title is a work thread.
   - `list_triggers` for the names of this project's scheduled tasks.
   - The project of a session: this project for its own threads; otherwise the project its coordinator's title names, following `parent_session_id` up to the coordinator. Only when no coordinator is found, the board file's project whose repository is among the session's sources (the first project listed wins; environments attach several repositories, so this is the weaker sign). A session that fits no project in the board file goes to `other`.
   - Write one file per project slug, one JSON line per session: `{"id", "title", "category", "cost_usd", "created_at", "model"}`, plus `"limit_hit": true` for a session whose record or last message shows it stopped on the weekly limit. `category` is the first that fits: `coordinator` for a coordinator; `scheduled` for a thread a scheduled task started, whatever its title is now; `computer_use` for a thread that drove an app or a browser by screenshots; `planning` for a plan, an overall design or a skill; `research` for research or a report; `code` for everything else, content such as articles included.
   - Work in batches of about eight `get_session` calls and append to the files after each batch. Return only the line count per project, the sessions it could not read, and the `rate_limit_info.resetsAt` of the newest session.
3. Append the board file's fixed estimates, if it has any (cost no project can list, such as check-ins that run in another channel), to this project's file as lines with an id of their own and a date inside the week.
4. For each project: read `<state collection>/<slug>` and save its data to a file; on a slug's first run there is none, so leave `--previous` out. Run `python3 <devkit>/scripts/usage_tally.py row --project <name> --slug <slug> --sessions <file> --previous <state file> --reset-weekday <day> --tz <zone>`, with `--partial` for every project but this one. The leftover row uses `other` as both name and slug. With `--previous`, a session counts for what it cost since the week began, so an old thread woken this week is counted, nothing is counted twice, and a rerun in the same week gives the same row. Write the printed `data` to `<usage collection>/<id>` and the printed `state` to `<state collection>/<slug>`, both with `set`.
5. List the usage collection, save the documents' data as a JSON array, save the board file's category budgets as a JSON object of category to dollars and its project shares as a JSON object of project name to dollars, run `usage_tally.py total --docs <file> --budgets <file> --project-budgets <file> --label <label from the board file> --reset-weekday <day> --tz <zone>` and write the result the same way. Delete usage documents older than 12 weeks.
6. Report inside the refresh reply:
   - One line with the week's total against the budget, and that the other projects' figures are floors.
   - `over` or `over_projects` not empty: one line per category or project with its amount, its budget and its costliest session. For each project in `over_projects`, also one owner todo (id `usage-project-<slug>`, skipped when it exists) that names its costliest sessions and the cut proposed.
   - `over_two_weeks` not empty: one owner todo per category (id `usage-<category>`, skipped when it exists) that names the costliest sessions and the cut proposed, such as moving a job down the ladder or stopping a task. The run itself stops nothing.
   - A session or repository that could not be read, and a project under `unbudgeted_projects`, are each named in one line, so a low total never hides a broken read.
7. Waste check (skill `improve`; the owner's standing ask is less usage and no wasted work): for each project with a repository in the board file (not `other`), `python3 <devkit>/scripts/usage_tally.py waste --sessions <its file> --since <the week's start, ISO>`. For each line it prints (a session far over its category's median, Fable or Opus on a scheduled run, the same work in several sessions), open one issue in that project's first repository: `python3 <devkit>/scripts/agent_task.py open --label improve --kind waste --key waste:<first session id in the line> --title "<short English title>" --what "<the line and the cut proposed>" --evidence-file <file with the line>`. An open issue with the same key adds nothing. Name the count in the reply in one line.
8. If `limit_hit` is true, that week's total is close to the real limit: say so, and propose to the owner new category budgets and project shares scaled to that figure (the `usage-cost` skill says how). Update the board file only after the owner agrees; never change budgets by yourself. If the reset day the subagent returned no longer matches the board file's reset weekday, say that too.
