---
name: pstack-route
description: The entry to pstack in Claude Code. Read poteto-mode, which picks the playbook for the work, and replace the Cursor-only parts pstack names with their Claude Code equivalents. Use at the start of a thread or task, and when the kind of work changes.
---

# pstack entry

pstack lives at `~/.claude/plugins/cache/cursor-plugins/pstack/<newest version>/` (below, `<pstack>`). The Skill tool refuses most pstack skills: read their files with the Read tool and follow them.

## 1. Enter

1. Before the first pstack file in a session, read `<pstack>/docs/harness/claude-code.md`. It maps Cursor tool, subagent and model names to Claude Code.
2. Load the `poteto-mode-auto` skill, or read `<pstack>/skills/poteto-mode/SKILL.md`, and follow it. It picks the playbook for the work.
3. A subagent the thread spawns reads only `<pstack>/skills/poteto-mode/worker.md`, named in the first line of its brief. The thread follows the playbook; the subagent does not read poteto-mode.

A read-only check of minutes and a light change (`rules/pr-flow.md`) need no pstack.

## 2. The repository wins

If the repository has `.claude/pstack-route.md`, read it first: its rows win over poteto-mode's choice. If its `CLAUDE.md` (or the `AGENTS.md` it imports) defines its own workflow with stages or gates, that workflow wins, and pstack covers only the steps it leaves open. Its merge policy wins where it is stricter than `rules/pr-flow.md`, never where it would merge with fewer checks.

## 3. What pstack names, and what to use here

pstack is written for Cursor. Where a skill or playbook names a part in the left column, use the right column. Where this table and the adapter (`docs/harness/claude-code.md`) disagree, this table wins: use the right column instead of skipping or falling back to plain text. The adapter still rules what the table leaves out, such as triaging Bugbot comments already on a PR and skipping routine calls like `update_state`.

| pstack names | Use in Claude Code |
| --- | --- |
| `/deslop` (cursor-team-kit) | Built-in `/simplify` |
| `control-ui`, `control-cli` (cursor-team-kit) | Built-in `/run`, the repository's `verify-<app>` skill (pstack `create-verification-skill` makes one), or Claude in Chrome. Claude Code has no built-in `/verify` |
| Bugbot review | Built-in `/code-review` |
| `/loop` | Built-in `/loop`. To run until a condition holds, `/goal`, in a terminal session only: it refuses a prompt relayed from a project thread |
| Cursor cloud agent | A project thread, or a subagent with a worktree |
| Cursor Automations | Scheduled tasks, GitHub Actions |
| Cursor Project coordinator | The Claude project's coordinator |
| `AskQuestion` (adapter: `AskUserQuestion`) | In a claude.ai project thread, which has no `AskUserQuestion`: a card for a choice (`request_decision`, or `post_widget` where that is the card tool offered), otherwise `post_message` |
| The todolist (adapter: `TodoWrite`) | In a claude.ai project thread: `update_progress_checklist`. Text outside the thread's tools reaches no one |
| Babysit's watching | In the cloud, subscribe to the PR's activity. On the Mac, built-in `/steward` |
| Opening a PR, Shipping | The current flow in `rules/pr-flow.md`. Built-in `/ship` is a candidate only, not yet tested with the hooks |

## 4. Before merging

`python3 ~/.claude/skills/devkit/scripts/pstack_usage.py size` prints the size. A hook holds the merge until these ran (a light change: only the third):

- A spec review: the `goal-check` skill. It finds what was asked and is missing, and what was added with nothing behind it.
- Built-in `/code-review` on the diff, unless only prose changed. It finds bugs.
- When text that later sessions follow changed: a fresh subagent of its own, after the last edit, with the path of [settings-text.md](settings-text.md) in its prompt; after a fix, one that reads only the fix. The hook knows `CLAUDE.md`, `AGENTS.md`, `.claude/**/*.md` and what the repository lists under `settings_text` in `.claude/devkit.json`: list a rule table or runbook kept elsewhere.
- For a global claude-devkit change, also pstack `interrogate` (`<pstack>/skills/interrogate/SKILL.md`). It stands in for `/code-review`.

Put the evidence (the commands run and their results, links) in the PR body's `Verification` section and in the final report.

## 5. After a correction or a lesson

A lesson is a correction, or a step that needed care and will come again. First find what led to it: the plan, rule or premise where it came in, not only the spot the owner named. Take the remark as far as its words go and no further, and do not answer one extreme with the other. Then read every text that speaks about that step and change the line that should have said it; add one only where none exists, and merge or remove what it makes needless, so the text does not grow. A check beats text, and a detail of one case stays in that work's record. Tell running threads at work on that step at once: they read the old text.

pstack `correct` (`<pstack>/skills/correct/SKILL.md`) handles a mistake that has happened before. Look for an earlier one in the repository's commits, PRs and reviews, and in the rule tables. Its rule table is the repository's `CLAUDE.md`, except a correction about how Claude works in any project, which goes to the table in claude-devkit's `CLAUDE.md` by PR. Never drop or weaken a Never, Always or must line, or a safety, merge or stop-and-ask rule: merge it or hand it to a check. An unattended run changes no text for a lesson or a repeat; it names it in its report. The owner can type `/reflect` (pstack `reflect`) to mine one session for lessons.

## 6. Records

`python3 ~/.claude/skills/devkit/scripts/pstack_usage.py report` shows which pstack files each session read, and which built-ins it ran as skills (`/code-review`, `/simplify` and the others above).
