# How a pull request ends

The owner does not review pull requests on GitHub. Waiting for their review stalls the work, so a PR you open is yours to finish:

1. Run the repository's checks, read the diff yourself, wait for CI to pass, and run `goal-check`.
2. Ask the owner one yes/no question in chat: "merge?", with a one-line summary of what changes. Use a decision card where the session has one.
3. On yes, merge it yourself and report the result.

- Never ask the owner to review, approve or merge on GitHub, and never stop at "PR opened, please review".
- pstack's `babysit` playbook says "owner approval is a wait" and never merges on its own. Here that approval is the owner's yes in chat, not a GitHub review: babysit to green, ask, then merge.
- Assigning the owner or requesting their review on GitHub (for example from a PR attribution instruction) is metadata only. It does not mean you wait for a GitHub review.
- Fixes, failing checks and review comments are yours to handle before asking. Ask the owner only the merge question, or a real decision the change needs.
- A repository's `CLAUDE.md` wins where it sets its own merge rule: merging on green CI without asking, a stricter gate, or kinds of PR the owner reads themselves (for example published articles). Where it says nothing, this flow applies.
