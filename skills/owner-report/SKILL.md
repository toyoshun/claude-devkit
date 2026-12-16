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
- Use Mermaid diagrams freely when the message explains a flow, a mechanism, how parts relate, or numbers to compare. Pick the type by content: a flowchart, a bar, line or pie chart, a quadrant, a mindmap. Mark whose step it is, automatic or manual, and status with `classDef` colors or emoji used as markers, never as decoration. Write short labels in the owner's language, and keep real tables as Markdown tables. Skip the diagram when one sentence says it, when the message will be read as plain text, or when the message's own skill or runbook fixes its format (a digest, a capped summary). Take colors from the project's documented diagram palette. Without one, leave nodes uncolored and mark roles and status with emoji and a dashed line for waiting; building a palette (`diagram-colors.md`) is a separate task for a project with a brand, never a step inside a report.
- When the owner must do something by hand (a console setting, a permission, a command to paste), design the whole change first and ask once, with every step, click and field in order, so they do not come back for a second round. The `api-keys` skill is this rule for keys.
- Facts follow "In every reply" in `rules/pstack-principles.md`. Write the markers in the owner's language; the grounding log (`scripts/grounding.py`) counts these forms: a last line `Sources:` or, in Japanese, `根拠:` (link and date read, file, command, thread), and the marks `inference`/`not checked` or `推測`/`未確認`. Example: `根拠: [Reduce hallucinations](https://platform.claude.com/docs/en/test-and-evaluate/strengthen-guardrails/reduce-hallucinations) (2026-12-16 閲覧)、scripts/call_log.py`.
- A proposal or recommendation rests on evidence checked now: each fact that carries it links its source with the date it was checked, a primary source (official docs, vendor terms, a paper) wherever one exists. Look for what would overturn it too (a shutdown, a price change, a term), and say plainly which option is the most rational and why. Before asking the owner to pay, subscribe or sign up, confirm from the vendor's current pages that the exact intended use works. The `research_gate.py` hook holds a message that skips this.
- End with at most one decision: the question, the options, and what happens with each, with your recommendation. Use a decision card when the tools offer one.
- An unattended run with nothing done sends no message.
- Never put revenue, traffic, client names or secrets into a message others may see.
- Before posting a digest or a report longer than a few lines, read `<pstack>/skills/unslop/SKILL.md` (pstack's newest version under `~/.claude/plugins/cache/cursor-plugins/pstack/`) and apply it.
