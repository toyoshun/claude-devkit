---
name: knowledge-refresh
description: Audit what a project has written down for later sessions (project memory, CLAUDE.md, repository skills) against the current code and state, then fix, merge or remove what drifted, unattended. Use when a scheduled knowledge refresh fires or the owner asks to clean up memory or stored notes. A session that finds one wrong stored fact fixes that entry only and does not run this skill.
---

# Knowledge refresh

A stale stored fact misleads the next session more than a missing one. Stock tools audit a repository's instruction files. Nothing stock audits project memory, so most of this skill covers that.

## Limits on every change

- **Rules never change.** Never, Always and must lines, merge and commit rules, safety and stop-and-ask rules are owner decisions, wherever they are stored. Never remove, weaken or reword one, whatever an audit proposes. When the code breaks a rule, report it as a possible bug. A path, command or name inside a rule may be updated when the evidence shows it moved; its meaning stays. Any line under a rules heading counts as a rule, with or without those words.
- A repository's `CLAUDE.md` or a skill's own upkeep section wins over this skill. Add evidence to a skill as a new dated finding. Never edit, merge or remove existing findings, and leave `## Open questions` alone, unless that upkeep rule allows it.
- Never edit a plugin cache. Leave out claude-devkit unless the refresh was scheduled for it alone. A change there follows `rules/pr-flow.md`.
- Evidence is the repository's code, config or git history, the state of its PRs and threads, or a later owner message. A page or feed justifies only an update to a version, link or price.
- Change only what is wrong, duplicated or dead. Do not reword for style.

## Repository instruction files

For each repository the refresh covers:

1. Run built-in `/doctor prompt-audit <path>` on its `CLAUDE.md` and on `.claude/`. A path keeps the audit off `~/.claude/`. It reports dead references, outdated instructions and files that contradict each other, with proposed edits, and changes nothing. If the session cannot run it, do the same check by reading the files against the code.
2. Use step 1 of pstack `no-prose` (`pstack-route` says how to read a pstack skill) to classify each claim. Delete only descriptive lines, never a rule, that restate code or an existing check. A rule that a check already enforces is a candidate for the owner, not a deletion. Skip the rest of no-prose: its step 2 deletes enforced rules and shrinks root files, and its step 3 ablation needs many isolated runs and a judge from another vendor.
3. Apply what passes the limits above in one PR per repository, following `rules/pr-flow.md`, with the evidence for each change.

## Project memory

Read the index and every file of the memory folder named in the session's memory instructions. An entry is one file, or one fact line in a long file. Look at the real thing that would show it is wrong now. Look for contradictions first, then repeats. The outcomes are adapted from the refresh mode of Every's `ce-compound` skill (EveryInc/compound-engineering-plugin).

| Outcome | When | Action |
| --- | --- | --- |
| Keep | Still true, or nothing contradicts it | Nothing. No "checked on" stamps |
| Update | Still right, but a fact drifted | Fix the fact in place |
| Merge | Two entries hold the same fact | Keep one, move the unique part into it, remove the other |
| Remove | Contradicted by evidence, replaced by a later owner decision, or a status line about ended work | Remove it |

- **Unverifiable is not false.** Owner decisions, preferences and outside facts rarely leave a trace in code. Age alone is never a reason to remove.
- **An owner decision outlives its thread.** Remove one only when a later owner decision replaces it. When two conflict and nothing says which is newer, keep both and ask once in the report.
- **A memory fact the repository now records** (in `CLAUDE.md`, code or git history) is removed from memory.
- Edit memory directly. Keep each file under its size limit and the index in step with the files. Memory has no history, so the report quotes every removed or merged line in full.

## Report

One short message to the owner, in their language, led by the outcome: entries checked, each change in one plain line, the removed memory text, PR links, any rule the code breaks, candidates (a rule a check already enforces or two files both state, a rule a new check could replace), and at most one question. Add the follow-ups a repository asks for after a skill change. A run that changed nothing says so in one line.

## Schedule

Monthly is enough for most projects. When the owner agrees, create one scheduled task per project that attaches its repositories and says: "Use the devkit:knowledge-refresh skill. Nobody is watching: do not wait for answers."
