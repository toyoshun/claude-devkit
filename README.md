# claude-devkit

A Claude Code plugin with shared pstack tooling that works in any repository.

## Contents

| Path | What it does |
| --- | --- |
| `skills/pstack-route/` | Picks the pstack entry point for the kind of work, and the skills to chain after it |
| `skills/goal-check/` | Before reporting "done", a fresh agent checks the real result against the owner's own words, ask by ask, with evidence it records itself. Its brief comes from `goal_gate.py brief` and its verdict goes through `goal_gate.py verdict` |
| `skills/knowledge-refresh/` | A monthly audit of what a project wrote down for later sessions (memory, `CLAUDE.md`, repository skills): fixes drifted facts and removes dead ones, never changes a rule. Adapted from the refresh mode of Every's `ce-compound` |
| `skills/unattended-run/` | How a scheduled task runs with nobody watching and how to set one up: a fresh session per run, a stored prompt that only points to a skill or runbook, a cheap exit when there is nothing to do, state recorded only after the report |
| `skills/converging-review/` | Makes multi-round review of written output by AI seats end: a facts memo with verbatim source quotes before writing, seats in one parallel round writing records to files, a closed yes/no rulebook as the only reason to block apart from facts, diff-only re-checks, a findings ledger that turns repeats into rules, and an optional two-writer step with a blind judge. Grew out of a long-running article review |
| `skills/owner-report/` | How a message to the owner reads: conclusion first, short, plain words, what was already done, at most one decision |
| `skills/status-board/` | Refreshes a cross-project status board (a claude.ai Dashboard artifact) from a project's threads, scheduled tasks and repositories; the morning run's reply covers the night. Once a week the board's project adds up what every project's sessions cost, by category and by project, and compares the sum with the budgets in the board file. A board file names the board and the repositories |
| `skills/learn/` | After an owner correction or a review finding: drops one-offs, tells a repeat from a first time with a small ledger in project memory, and gives a kept lesson one home at the narrowest scope and in the strongest form (a check before text). `tests/test_rules_budget.py` caps the always-loaded rules |
| `skills/improve/` + `agent_task.py signals` | One improvement loop for every project, with what "better" means kept per repository in its charter (`improve` in `.claude/devkit.json`): scripts with no model measure, a signal off its threshold opens one issue routed to the fixer, a thread or the owner, and a change stays only if the same number improves. Runs as the last step of a scheduled job the repository already has. `scripts/report_check.py` turns the owner's repeated report corrections (conclusion first, short, no bare IDs, no open gaps) into such a signal |
| `skills/api-keys/`, `skills/owner-approvals/`, `skills/mac-installs/` | Read only when the rare step comes up; their always-held lines stay in `rules/rare-steps.md`. `api-keys`: design a key layout before asking the owner for any key (one key per purpose, clear names, least permission, a spend cap, network secrets over environment variables, one complete step list). `owner-approvals`: an owner's approval that another session carries out travels as a record one tool writes and the acting tool checks, never as retold words. `mac-installs`: software goes onto the owner's Mac without asking, but only after its source and signature are checked, including installs by computer use |
| `skills/usage-cost/` | How to measure a session's cost and split it by stage, what drives a thread's cost, and how to set or scale a weekly budget |
| `skills/site-monitor/` + `scripts/site_monitor.py` | Watches a published site from outside with no keys: `health` (home page and every sitemap page answer, scheduled posts went out, speed) a few times a day, next to an outside 5-minute uptime pinger; `links` (links work, affiliate hosts never requested) and `expiry` (TLS certificate, domain registration, missing WordPress security release) daily; `selftest` (fails when a check stops catching a planted fault) daily; `summary` (uptime share, median and 95th-percentile speed, links that refuse robots, from its own log or from the GitHub Actions runs) weekly; `visits` (counts people in a raw access log apart from this monitor, whose User-Agent is `site-monitor/1.0`, and other robots). The skill sets up the scheduled runs and says how to respond: fix first, then report what was done. Each site sets `site_monitor` in `.claude/devkit.json` |
| `scripts/agent_task.py` + `templates/agent-task.yml` | Hands findings to a Claude fixer in GitHub Actions. A producer files one `agent-task` issue per finding: a monitor or a digest runs `agent_task.py open`, and a failed scheduled CI run runs `agent_task.py ci-failure` from a job in the CI workflow (the job is in the template's header). Each issue is deduplicated by a key and holds what, evidence, a done-when command and a kind. The workflow, copied into a repository, runs Claude Code on the Claude plan (`CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`; `ANTHROPIC_API_KEY` as a fallback) with no write token, at most `max_runs_per_day` and `max_runs_per_month` attempts and one attempt per issue, runs the repository's verify command, and opens a PR. When CI on it finishes, the PR is squash-merged only if every check passed, its kind is in `auto_merge_kinds`, the diff is small and it touches no blocked path (`.github/`, `.claude/`, `CLAUDE.md`, `AGENTS.md`, plus the repository's own); otherwise the issue and PR get `needs-owner`. Settings: `agent_tasks` in `.claude/devkit.json` |
| `scripts/gemini_run.py` | Hands a thread's bulk work to Gemini and writes only the answer to a file, with one summary line (tokens, estimated cost) on stdout: `read` answers a question from pages, files and Google Search; `review` has Gemini 4 Carbon criticise a plan or design; `research` runs the Deep Research agent; `fetch` picks up a research run later. Every answer cites its sources. The key layout is under "Gemini key" below |
| `scripts/managed_agent_run.py` | Starts one Claude Managed Agents session on a repository (paid by the API credits of the linked Console organization, not by the Claude plan's usage limits), waits for its final message, and writes it as a report plus any ```patch block as a separate file, so the calling job, not the sandbox, decides what to push. Used by GitHub Actions jobs that wake an agent on an event, such as a `site-monitor` issue. Needs `ANTHROPIC_API_KEY`; `GITHUB_TOKEN` (read-only) mounts a private repository |
| `scripts/pstack_usage.py` | Stop hook. Records which pstack skills a session used and flags skipped chain steps once, at the end of the turn. All of these stay quiet for a light change (small, in one repository, not touching session or CI setup, not claude-devkit). For a bigger change, and for a session that changed nothing but ran 15 or more tool calls of work (a research thread), it asks once for a pstack entry when the session read none; chain skills such as `goal-check`, and the `poteto-mode` skill without a playbook, are not an entry. At every size it asks once for a Fable review when a session wrote a plan (the plan-only entry of `pstack-route` or `architect`) or edited a `SKILL.md` and no Fable model took part. `size` prints the size and why, `report` lists the records |
| `scripts/goal_gate.py` | UserPromptSubmit, PreToolUse, PostToolUse and Stop hooks, plus the CLI they drive. Every message from the owner becomes an ask. While an ask has no planned check, the first edit inside a repository or `/mnt/project-files` and the first `git commit` are denied, and so, once, is the 15th work call of a session that has changed nothing; writes outside repositories, such as a plan file in the scratchpad, pass. Resolving the thread and merging a PR are denied until the status passes: each ask is covered by the plan (`goal_gate.py plan --file <it>`), its commands passed in `goal_gate.py run` on the current files, and, when the checker is required (a change bigger than light, 15 or more work calls, or a judge check, unless the change stays inside `own_review`; always when an ask is excused as not a request), a fresh agent started with the exact output of `goal_gate.py brief` recorded a verdict of met for every ask with `goal_gate.py verdict`. A merge is also denied while verified work is uncommitted. Each owner post and decision request gets the status added; a terminal session's last reply must show it. The CLI works only as one Bash command in a session with these hooks, which inject the session and agent ids. Its records sit in a `goal-gate` folder inside the records folder and count only when the hook attested the file the CLI wrote. `goal_gate.py status` prints the status |
| `scripts/context_budget.py` | PostToolUse hook. Reads the conversation's size from the transcript (in claude.ai project threads, whose hooks get no transcript, estimates it from the tool calls' sizes) and, the first time it passes 200k tokens and each 100k after, tells Claude to finish the step and hand off to a fresh thread, because every call re-reads the whole conversation. `rules/thread-budget.md` says how |
| `scripts/cleanup.py` | Removes what sessions left behind, as a dry run unless given `--apply`. `local` removes finished worktrees (clean, idle two days, no open PR, commits on the remote or in the closed PR) and their local branches, prunes stale worktree records and runs `uv cache prune`; `bootstrap.sh` runs it once a day under `~/dev` (`DEVKIT_CLEANUP_ROOT` changes that, log in `~/.claude/devkit-cleanup.log`). `branches` deletes remote branches whose PRs closed with that tip; `files` sweeps a shared folder of entries older than 30 days that its `.cleanup-keep` file and docs do not name. What it cannot decide it lists for the owner |
| `scripts/keep_awake.py` | UserPromptSubmit, PostToolUse, Stop, StopFailure and SessionEnd hooks. On a Mac, keeps it from idle sleep while Claude works (so Remote Control sessions and the Codex runs they start are not cut off). Each hold is a timed `caffeinate`: 20 minutes, renewed while tool calls continue; 30 minutes after a turn ends (`DEVKIT_AWAKE_GRACE_MIN` changes that), or 3 hours while the turn left background tasks running (a dev server left running counts, so each turn then holds 3 hours); released when the session ends. The display still sleeps; closing the lid still sleeps the Mac. Does nothing where `caffeinate` is missing |
| `scripts/install_gate.py` | PreToolUse hook on Bash, on macOS only. The owner wants installs checked, not asked about. An app copied into `/Applications` or a package run through `installer` must first pass `install_gate.py verify <path>` (code signature and Gatekeeper, which covers Apple's notarization and malware scan). A source Claude must vet first (a web script piped into a shell, a third-party Homebrew tap, global pip, npm, cargo, gem and similar installs, `sudo`) is refused once with a checklist; the same command again within 30 minutes passes. Every install that passes is logged to `~/.claude/devkit-installs.log`. Project-local dependencies are not touched |
| `scripts/model_guard.py` | PreToolUse and UserPromptSubmit hook that makes `rules/thread-budget.md`'s model split hold. A session whose own model is Fable (from the transcript, or in a claude.ai project thread from the hook payload's `model`; a subagent's own model never counts, so Fable subagents such as pstack's arena seats work anywhere), or whose first prompt carried `[fable-plan-only]`, may read, look things up, use subagents, chat, write memory, edit Markdown and text files (skills included) and run 25 shell commands that write no code, start no other agent and merge nothing; anything else is denied with the handoff to follow, and after 200 calls (subagents not counted) only chat, memory and Markdown edits remain. A thread whose model is not Fable may not be started with the marker. In every session, `start_thread` must name a model (a Fable one only with the marker in its instructions) and `start_remote_control` must name one that is not Fable. An Opus main loop's mechanical calls (shell, screen, device, browser) are counted; after 25 in a row with no edit, subagent or message between them the next is denied (at most twice a session), asking that routine steps go to a Sonnet or Haiku subagent, and `model_guard.py report [days]` prints per model the sessions, routine calls and nudges. `tests/live_model_guard.sh` checks it in a real Claude Code |
| `scripts/settings_hooks.py` | Run by `bootstrap.sh`. Copies the hooks in `hooks/devkit-hooks.json` into `~/.claude/settings.json` with absolute paths, marked `DEVKIT_HOOK=1`, replacing earlier devkit entries and keeping everything else. claude.ai project threads load the plugin's skills but never run its hooks, while settings hooks run everywhere. The plugin's own `hooks/hooks.json` only runs `bootstrap.sh` at session start until the settings hold devkit's hooks, so no hook runs twice. A hook whose checkout is gone does nothing |
| `scripts/call_log.py` | PostToolUse and PostToolUseFailure hook. Where the host passes hooks an empty `transcript_path` (claude.ai project threads), logs each tool call in the transcript's own format to `~/.claude/devkit-transcripts/`, and the hooks that read the transcript read that log instead |
| `scripts/edit_check.py` | PostToolUse hook. Checks the one file just edited: ruff for `*.py`, plus the repository's own checks from `.claude/devkit.json` |
| `scripts/skill_audit.py` | SessionStart hook and command. Flags risky lines in installed skills and plugins: scripts downloaded and run on the spot or saved to run later, shell commands run when a skill loads, hidden encoded commands, and data sent to outside servers. Lines a person judged safe go in `scripts/skill_audit_reviewed.txt` |
| `scripts/usage_tally.py` | Command for the weekly usage tally on the status board. `ids` finds the session ids that other projects left in commits and pull requests; `row` turns one project's sessions of the last complete week into its board document by category; `total` adds the projects up and names the categories and projects over the budgets the board file supplies (`--budgets`, `--project-budgets`; no dollar amounts or time zone are built in), and the categories over two weeks in a row; `waste` lists one project's sessions that cost far more than their category's median, Fable or Opus on a scheduled job, and work redone under the same title (exit 1 when it lists any, so it can be an `improve` signal). The `status-board` skill says how to run it |
| `scripts/blast_radius.py` | CI check for this repository. A PR body must have a `## Blast Radius` section saying what changes in every project, because every change here reaches all of them. The report after merging restates it |
| `scripts/reply_language.py` | Makes Claude rewrite a reply to the owner in Japanese when it slipped into English. PreToolUse on chat-posting MCP tools (`post_message`, `edit_message`) denies the post; the Stop hook does the same for terminal replies. Code, URLs and paths do not count |
| `scripts/research_gate.py` | Holds work that has no information gathering behind it, judged from the session's own tool calls. A request that the owner pay, subscribe or sign up is denied until something was looked up on the web since the last message and the message links its source. A pick or a fact about an outside tool (a pick, price, terms or end of service; plain words such as "supports" or 使えます do not count) is denied once when nothing was looked up and no thread was read since the last message. The first step that makes a deliverable in a session that looked nothing up is denied once: an edit of a repository file, a new file in the project's shared folder, or a tool that creates a document, a page, a design, an image or audio. Lookups are web search and fetch, browser reads, a subagent call whose own subagent searched, `gemini_run.py` and registry commands; memory and local files do not count. PreToolUse on owner-facing posts, file edits and creating tools; Stop for terminal sessions, where every case blocks once. |
| `scripts/install_pstack.sh` | Installs pstack. Retries with growing waits (15s, 45s, 135s, ...) because GitHub answers 429 when many containers clone at once, and counts it installed only when pstack's files are on disk |
| `scripts/bootstrap.sh` | SessionStart hook. Updates the checkout from GitHub (at most every 3 hours, only on a clean `main`), starts `install_pstack.sh` in the background when pstack is missing (at most every 30 minutes, log in `~/.claude/pstack-install.log`), rebuilds the `poteto-mode-auto` copy, registers the hooks in `~/.claude/settings.json` and fills `~/.claude/rules/`. It copies the current rules every time (including `rare-steps.md`), removes the retired copies `api-keys.md`, `owner-approvals.md` and `mac-installs.md` from `~/.claude/rules/`, and once a day starts `cleanup.py local` when `~/dev` exists and never overwrites existing model or Codex rules |
| `rules/` | `pstack-principles.md` (pstack's principles, short, loaded in every session, plus the owner's rules to research existing tools before building and to use diagrams freely when explaining to the owner), `thread-budget.md` (one goal per thread, hand off after three merged PRs or at the context note, small tool output, short scheduled runs, removing what a task made before it ends, and the one table of which model or vendor takes each step, with hard plans, overall designs and skill changes on Fable), `usage-ladder.md` (the subscription is for building, judging and R&D; a job that runs daily or more often goes to a script, then a narrow API call, then a Managed Agent, and to a thread only for what nothing lower can do; how a weekly budget kept in the status board's board file is applied; each business on its own API workspace with a spend cap), `rare-steps.md` (the always-held lines for keys and secrets, an owner's approval carried out by another session, and installs on the owner's Mac, each naming the skill to read before the step), `chrome-tabs.md` (Claude in Chrome sessions cannot reuse another session's tab group, so each closes its own tabs before its turn ends and leaves no group behind), `pr-flow.md` (checks scaled to the change's size: light, full or global; a PR ends with the session merging on its own checks and green CI, with an independent check for changes that reach every project, never a GitHub review request), pstack model roles, and `pstack-codex.md` (only for the pstack seat that uses the Mac's local `codex` command). Codex cloud tasks need neither the command nor this rule |
| `templates/` | What to paste when starting a new project: `cloud-setup.sh`, `project-instructions.md`, `kickoff.md`; `agent-task.yml` for the fixer above |
| `install.sh` | Installs everything into `~/.claude` |

## Start a new project

The goal is a new project that works like an established one from its first thread. Three pastes, all from `templates/`:

1. **Cloud environment.** In the environment's settings, paste `templates/cloud-setup.sh` as the setup script. It installs claude-devkit (which installs pstack) and each repo's locked dependencies (`uv.lock`, `package-lock.json`). The same script works for every project, so one personal environment can serve all of them. Set its network access to unrestricted: an environment Claude creates starts limited to package registries, so outside APIs and git clones of repositories not attached to the session can fail.
2. **Project instructions.** Paste the block in `templates/project-instructions.md`. It holds only what devkit's rules do not say: reading `pstack-route` at a thread's start, how a coordinator picks a new thread's model, Codex use, the language rule and how to report to the owner. The same block works for every project.
3. **First message.** Paste the block in `templates/kickoff.md` into the project's first thread. Claude then checks the install, writes `CLAUDE.md`, adds `.claude/pstack-route.md` and `.claude/devkit.json` only when the repo needs them, adds CI if missing, and saves the project's decisions to memory. If the repository is empty, it first pushes one empty commit to `main`, because a pull request needs a base branch.

On a Mac, the one-time install below is enough for every project. Where the local `codex` command exists (only on the Mac), `bootstrap.sh` also installs `pstack-codex.md` for the Codex seat in pstack. Codex cloud tasks need neither the command nor the rule. Personal Mac settings such as a Codex update wrapper stay outside this repository.

## Where new tools go

When any project creates or changes a skill, rule, hook or check, Claude decides whether every repository could use it unchanged. Generic ones come here by PR; repository-specific ones stay in that repository (`.claude/skills/`, `.claude/pstack-route.md`, `.claude/devkit.json`). The principles rule and the `pstack-route` chain both carry this step, so it applies in every project. Other machines pick up the change on their own: the Mac checkout updates itself at session start, and each fresh cloud container clones the latest.

## Install

Mac:

```bash
git clone https://github.com/toyoshun/claude-devkit ~/dev/claude-devkit
bash ~/dev/claude-devkit/install.sh
```

This links `~/.claude/skills/devkit` to the checkout, so Claude Code loads it as a plugin. `--copy` copies instead of linking. If pstack is missing and the `claude` command exists, it installs pstack too, with 3 attempts. If those fail (in a cloud setup script, usually GitHub's 429), the next session start retries in the background with 5 attempts and the session goes on meanwhile. It keeps itself current: at session start, `bootstrap.sh` runs `git pull --ff-only` when the checkout is on `main` with no local edits, at most once every 3 hours (`DEVKIT_SYNC_INTERVAL_MIN` changes that). Hooks use the new scripts right away; new skills and rules load from the session after. A failed pull never stops the session.

Cloud environment: use `templates/cloud-setup.sh` (see above), or add this one line to an existing setup script.

```bash
git clone --depth 1 https://github.com/toyoshun/claude-devkit /opt/claude-devkit && bash /opt/claude-devkit/install.sh
```

Rerunning is safe. Rules files are loaded at session start, so run `install.sh` before the first session (a setup script does).

## Before installing an outside skill

Clone it into an empty folder and run the audit on it. Exit code 1 means it found something; read each line before installing.

```bash
git clone --depth 1 <skill-repo-url> /tmp/skill-check
python3 -I ~/.claude/skills/devkit/scripts/skill_audit.py /tmp/skill-check
```

Installed skills are audited again at every session start, so an update that adds a risky line shows up before the skill is used. The audit joins lines continued with a backslash and reads each one; it does not read meaning: a clean result lowers the risk and does not prove a skill safe.

## Per-repository additions

- `.claude/pstack-route.md`: entry rows and chain rows for that repository only. The `pstack-route` skill reads it first, and its rows win.
- `.claude/devkit.json`: extra checks after each edit. Each matching file's relative path is appended to `run`, which runs from the repository root. `python3` uses `.venv/bin/python` when it exists.

```json
{
  "edit_checks": [
    {"glob": "docs/*.md", "run": ["python3", "tools/lint.py"]}
  ]
}
```

A check that prints anything exits 2, which shows the output to Claude without stopping the work.

`own_review` in the same file lists paths (globs) that the repository's own review gate covers, such as `["content/articles/*", "content/backlog.toml"]` in a repository where review seats and the owner read every article (a ledger-only change matches too). `*` also matches `/`. When every changed file matches, the goal gate does not require the `goal-check` agent.

`usage_rules` in the same file adds rules to the Stop hook. When a session edits a file that matches `edited` and never reads that `skill`'s `SKILL.md` (a subagent's read counts), the Stop hook asks once with `message`. The skill can come from the repository, devkit, or any plugin (`Skill` with `plugin:name` counts). `*` in `edited` also matches `/`. A repository without `usage_rules` sees no change.

```json
{
  "usage_rules": [
    {"edited": "content/*/article.md", "skill": "article-review",
     "message": "Run the article review before you stop."}
  ]
}
```

## Gemini key

`scripts/gemini_run.py` sends no key in a cloud session: the environment's network secret adds it, so no command can print it.

- Google side: a dedicated billing project with a spend cap, billed after use (postpaid); the cap is the only limit on spending, and the Google AI Pro plan's $10 monthly Cloud credit is meant to be claimed onto its billing account (Google Developer Program benefits page). The key is restricted to the Gemini API. A business keeps its own project and key.
- Claude side: in each cloud environment whose threads use it, a network secret named `GEMINI_RESEARCH` with host `generativelanguage.googleapis.com`, header `x-goog-api-key`, no prefix. A new session picks it up.
- On a Mac, `GEMINI_API_KEY` from the keychain, when set, is sent instead.
- An environment that already adds another key for the same host, such as a business's own Gemini key, makes the script spend that key. That is right when the work is that business's own; otherwise add no second secret for the host in that environment, and run the work from an environment that has `GEMINI_RESEARCH`.

## Records

One file per session: `/mnt/project-files/pstack-usage/` in the cloud, `~/.claude/pstack-usage/` on a Mac. Set `PSTACK_USAGE_DIR` to change it.

```bash
python3 ~/.claude/skills/devkit/scripts/pstack_usage.py report
```
