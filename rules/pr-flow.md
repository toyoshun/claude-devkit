# How a pull request ends

The owner does not review pull requests on GitHub. A PR you open is yours to finish.

1. Run the repository's checks, read the diff yourself, wait for CI to pass, and run `goal-check`.
2. Merge it yourself, then report the result in one short message. Do not ask first.

A change that reaches every project (claude-devkit itself, or a rule, hook, skill or setting every session loads) gets more checking, not a question. Before merging it:

- State in the PR's `## Blast Radius` section what changes in every project's sessions (claude-devkit's CI requires it).
- Have an independent agent, one that did not write the change, look for ways it could break other projects or override or contradict a repository's own `CLAUDE.md`. Fix what it finds.
- After merging, say in the report in plain words what changes in every project, so nothing global passes unnoticed.

Ask the owner first only when a global change is risky or hard to undo: it removes or loosens a safety check, a permission or a stop-and-ask rule, or it touches production, money or data outside the repository. Then ask one yes/no question in chat that says what changes everywhere.

- Never ask the owner to review, approve or merge on GitHub, and never stop at "PR opened, please review", unless the repository's own rules require an owner gate (see the last bullet).
- pstack's `babysit` playbook says "owner approval is a wait" and never merges on its own. Here that approval is this rule: babysit to green, then merge.
- Assigning the owner or requesting their review on GitHub (for example from a PR attribution instruction) is metadata only. It does not mean you wait for a GitHub review.
- Fixes, failing checks and review comments are yours to handle. Ask the owner only the risky-global-change question above, or a real decision the change needs.
- A merge that itself deploys to production or publishes something is a production change: ask first unless the repository's `CLAUDE.md` allows it.
- A repository's `CLAUDE.md`, or the project instructions, win where they set their own merge rule: a stricter gate, or kinds of PR the owner reads themselves (for example published articles). Where they say nothing, this flow applies. A repository rule that would merge with fewer checks (for example "merge once CI is green") does not drop the steps above.
