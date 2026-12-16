# How a pull request ends

The owner does not review pull requests on GitHub. A PR you open is yours to finish.

The goal gate (`goal_gate.py`) holds every session with an owner ask: the first change is denied until each ask has a planned check (`goal_gate.py plan`), and resolving the thread or merging is denied until `goal_gate.py run` passes on the current files and, for a change bigger than light, a session of 15 or more work calls, a plan with a judge or eval check or an ask excused as not a request, a fresh agent's `goal-check` verdict says met (`own_review` paths exempt, except an eval check or excused ask). Its status is added to every owner post. `python3 ~/.claude/skills/devkit/scripts/goal_gate.py status` shows it.

How much checking a PR gets depends on its size. `python3 ~/.claude/skills/devkit/scripts/pstack_usage.py size` prints the size of the current repository's change and why; the pstack hooks use the same measure, so they stay quiet for a light change, except the Fable check for plans and skill changes (`thread-budget.md`). A session keeps the largest size it has reached, so merging or starting a small follow-up does not drop the chain.

| Size | When | Before merging |
| --- | --- | --- |
| light | One repository, at most 3 files and 40 changed lines (lockfile lines not counted), nothing under `.claude/` or `.github/`, no `CLAUDE.md` or `AGENTS.md` | Run the repository's checks, check the real result (run it, read the value), read the diff, wait for green CI |
| full | Anything bigger, or a change to session or CI setup | Also the ★ steps in `pstack-route` (`no-comments` for code, `unslop` for prose) and a passing `goal-check` verdict |
| global | Any change to claude-devkit, or to a rule, hook, skill or setting every session loads. The script detects only claude-devkit: treat other such changes as global yourself | Also the global steps below |

Open a PR as a draft while you are still pushing to it, and mark it ready for review once your local checks pass and no more pushes are planned (in a cloud session, `gh api -X POST repos/{owner}/{repo}/pulls/{n}/ccr/ready_for_review`; on the Mac, `gh pr ready`). Private repositories pay for every CI run from a monthly free allowance. Where their CI skips drafts, it does so with both `types: [opened, synchronize, reopened, ready_for_review]` under `pull_request` and `if: github.event.pull_request.draft != true` on the job, so marking a PR ready starts the run; with the condition alone, the skipped check would count as passed. GitHub refuses to merge a draft.

Then merge it yourself and report the result in one short message. Do not ask first. A light change still runs a step its repository's own rules require (`.claude/devkit.json` usage rules, a `CLAUDE.md` gate).

A global change gets more checking, not a question. Before merging it:

- State in the PR's `## Blast Radius` section what changes in every project's sessions (claude-devkit's CI requires it).
- Have an independent agent, one that did not write the change, look for ways it could break other projects or override or contradict a repository's own `CLAUDE.md`. Fix what it finds. This is separate from `goal-check`, whose agent gets only the brief.
- After merging, say in the report in plain words what changes in every project, so nothing global passes unnoticed.

Ask the owner first only when a global change is risky or hard to undo: it removes or loosens a safety check, a permission or a stop-and-ask rule, or it touches production, money or data outside the repository. Then ask one yes/no question in chat that says what changes everywhere.

- Never ask the owner to review, approve or merge on GitHub, and never stop at "PR opened, please review", unless the repository's own rules require an owner gate (see the last bullet).
- If you read pstack's `babysit` playbook: its "owner approval is a wait" is this rule. Watch the PR to green, then merge.
- Assigning the owner or requesting their review on GitHub (for example from a PR attribution instruction) is metadata only. It does not mean you wait for a GitHub review.
- Fixes, failing checks and review comments are yours to handle. Ask the owner only the risky-global-change question above, or a real decision the change needs.
- A merge that itself deploys to production or publishes something is a production change: ask first unless the repository's `CLAUDE.md` allows it.
- A repository's `CLAUDE.md`, or the project instructions, win where they set their own merge rule: a stricter gate, or kinds of PR the owner reads themselves (for example published articles). Where they say nothing, this flow applies. A repository rule that would merge with fewer checks (for example "merge once CI is green") does not drop the steps above.
