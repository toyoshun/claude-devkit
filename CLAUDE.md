# claude-devkit

A Claude Code plugin with shared tools for any repository: pstack routing, a pstack usage record, checks right after each edit, and pstack's principles as an always-on rule. See `README.md` for contents and install steps.

## Rules

- Only put things here that every repository can use unchanged. Anything specific to one repository (its content, domain skills, its own checks) goes in that repository's `.claude/pstack-route.md` and `.claude/devkit.json`.
- Write everything in this repository in English: code, comments, script output, docs, skills and rules. The owner talks to Claude in Japanese; `templates/project-instructions.md` stays Japanese because the owner pastes it into project instructions.
- Hook scripts (`scripts/*.py`) use the standard library only and stay Python 3.9 compatible, because hooks run under the Mac's system python3.
- A failing hook never stops the session.
- `install.sh`, `scripts/install_pstack.sh` and `scripts/bootstrap.sh` are idempotent and run on macOS bash 3.2.
- Every change here reaches every project. A PR body states what changes everywhere under `## Blast Radius` (CI checks it), and `rules/pr-flow.md` adds an independent check before merging.
- No secrets, personal data, or any repository's operational data. This repository is public.

## Repeated corrections and what holds them

The rule table pstack `correct` keeps. Add a row when an owner correction about how Claude works in any project repeats; drop a row once its mistake cannot happen.

| Correction | Held by |
| --- | --- |
| A goal, limit or extreme reading the owner never set | `## Added` in `study_gate.py`; `goal-check/brief.md` part 2 |
| A report is not short, not conclusion first, has bare IDs or leaves a gap more research could close | `scripts/report_check.py` on reports a job writes; in threads its `pre-tool` hook (bare IDs) and the `goal-check` subagent, which `coordinator_check.py` waits for |
| A message the owner cannot follow | `coordinator_check.py` holds each longer draft once for a rewrite with pstack `bro` |
| A proposal without evidence, a clear pick or current dated sources | `report_check.py --proposal` |
| Usage too high, redone work, steps too heavy for the work | `usage_tally.py waste` in the weekly tally (`status-board`), one `improve` issue per finding |
| Owner steps not click by click, or handed over before Claude did its part; asking what could be decided | The `goal-check` subagent reads the message (`coordinator_check.py` waits for it); `scripts/report_check.py` refuses an ask to merge or review on GitHub |
| A plan or make with no study of how it is made or of our own material | `scripts/study_gate.py` (hook), `goal-check` |
| Asking to pay with no lookup first | `scripts/research_gate.py` (hook) |
| Built-in browser, not the owner's Chrome; tabs left open | `scripts/never_gate.py` (hook) |
| Saying the owner decided something without their words; a wording the owner refused, such as internal ids | `plugins/coordinator-checks/scripts/owner_words.py` (hook) |
| The coordinator's own reading steering a thread | `plugins/coordinator-checks/scripts/pass_on.py` |
| Settings text growing, or stacked on top without tidying it | pstack `correct`; `pstack_usage.py premerge` (`settings-text.md` reviewer); `tests/test_rules_budget.py` caps this file, `rules/` and `skills/`; other repositories cap their own |
| Lessons of a work not carried into the next one | `coordinator_check.py` and `pstack_usage.py premerge` (no `Carry-over:` list, no result and no merge) |
| A rule that must hold written as text, with nothing checking it | `tests/test_rule_holds.py` refuses a new one in `rules/`, in the rules above or in this table; `coordinator_check.py` holds project instructions |
| Reviews a rule asked for were skipped before a merge | `scripts/pstack_usage.py premerge` (hook) |

## Checks

```bash
uv sync --frozen
bash -n install.sh scripts/bootstrap.sh scripts/install_pstack.sh templates/cloud-setup.sh
uv run ruff format --check . && uv run ruff check . && uv run mypy && uv run pytest -q
```
