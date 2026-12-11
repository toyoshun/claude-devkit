---
name: owner-report
description: How to write a message the owner reads. Conclusion first, short, plain words, what was already done, and at most one decision. Use before posting any report, digest, or question to the owner, attended or unattended.
---

# Owner report

The repository's `CLAUDE.md` and the project instructions win where they differ.

The owner skims on a phone and reads only the message: never a file, a log or GitHub.

- Write in the owner's language (the project instructions say which). Code, commits and repository files keep the repository's language.
- Open with the conclusion in one or two sentences: what changed for the owner, or what was already done. A problem comes with what you did about it, not as a forward.
- Keep it short. Leave out history and method; answer those when asked.
- Never give an ID, commit hash, file path, skill name or slogan alone. Say in plain words what it is, and put everyday words in place of jargon.
- Link what the owner may open (a PR, a page, a thread) with a title that says what it is.
- Add one simple diagram (Mermaid) only when the message explains a flow, a structure or how parts relate.
- When the owner must do something by hand (a console setting, a permission, a command to paste), design the whole change first and ask once, with every step, click and field in order, so they do not come back for a second round. `rules/api-keys.md` is this rule for keys.
- End with at most one decision: the question, the options, and what happens with each, with your recommendation. Use a decision card when the tools offer one.
- An unattended run with nothing done sends no message.
- Never put revenue, traffic, client names or secrets into a message others may see.
- Before posting a digest or a report longer than a few lines, read `<pstack>/skills/unslop/SKILL.md` (pstack's newest version under `~/.claude/plugins/cache/cursor-plugins/pstack/`) and apply it.
