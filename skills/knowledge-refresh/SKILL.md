---
name: knowledge-refresh
description: Audit what a project has written down for later sessions (project memory, CLAUDE.md, repository skills) against the current code and state, then fix, merge or remove what drifted, unattended. Use when a scheduled knowledge refresh fires or the owner asks to clean up memory or stored notes. A session that finds one wrong stored fact fixes that entry only and does not run this skill.
---

# Knowledge refresh

Sessions keep adding facts to memory, `CLAUDE.md` and skills. Nothing takes them out. A stale fact misleads the next session more than a missing one, and two notes that disagree are worse than either alone. This audit keeps the store trustworthy. Adapted from the refresh mode of Every's `ce-compound` skill (EveryInc/compound-engineering-plugin).

## Scope

Read only what this project owns:

1. The project memory folder named in the session's memory instructions: its index and every file.
2. In each repository the refresh was scheduled for (or, when the owner asks in a session, each repository attached to it): `CLAUDE.md` (and any file it imports), `.claude/skills/*/SKILL.md`, `.claude/pstack-route.md`, `.claude/devkit.json`.

Leave out claude-devkit unless it is the only repository the refresh was scheduled for. A change there reaches every project and follows `rules/pr-flow.md`. Never edit a plugin cache.

Where a repository's `CLAUDE.md` or a skill's own upkeep section sets rules for its entries (dated findings, open questions, account copies of skills), those rules win over everything below.

## What may change

- **Rules never change.** Never, Always and must lines, merge and commit rules, safety and stop-and-ask rules, in `CLAUDE.md`, skills and memory, are owner decisions. Never remove, weaken or reword one. When the code breaks a rule, report it as a possible bug; the rule stays. A path, command or name inside a rule may be updated when the evidence shows it moved; the rule's meaning stays.
- **Facts that describe the state may change:** paths, commands, names, versions, links, counts, and status lines ("PR open", "waiting on X").
- **Skill findings are evidence.** New evidence goes in as a new dated finding. Never edit a finding's text or date, and never merge or remove findings except as the repository's own rule allows. Leave `## Open questions` alone.
- **Evidence** means the repository's own code, config or git history, the state of its PRs and threads, or a later owner message. A page or feed justifies only an Update to a version, link or price.

## Check each entry

An entry is one memory file, or one fact line inside a long one. For each:

1. Find what would show it is wrong now, and look at that real thing.
2. Look across the set for entries that repeat or contradict each other. Contradictions first: one of them misleads every session that reads it.
3. Give it one outcome:

| Outcome | When | Action |
| --- | --- | --- |
| Keep | Still true, or nothing contradicts it | Nothing. No "checked on" stamps |
| Update | Still right, but a fact drifted | Fix the fact in place |
| Merge | Two entries hold the same fact | Keep one, move the unique part into it, remove the other |
| Remove | Contradicted by evidence, replaced by a later owner decision, or a status line about work that has ended | Remove it |

- **Unverifiable is not false.** Owner decisions, preferences and outside facts rarely leave a trace in code. Age alone is never a reason to remove.
- **An owner decision outlives its thread.** Remove one only when a later owner decision replaces it. When two owner decisions conflict and nothing says which is newer, keep both and ask the owner once in the report.
- **A memory fact the repository now records** (in `CLAUDE.md`, code or git history) is removed from memory: the repository is the source of truth.
- **Do not reword** for style. Change only what is wrong, duplicated or dead.

## Apply

- Memory: edit directly, keep each file under its size limit, and keep the index in step with the files (every file listed, no dead links). Memory may have no history, so the report quotes every removed or merged line in full.
- Repository files: one PR per repository, following `rules/pr-flow.md`, listing each change with its evidence.

## Report

One short message to the owner, in their language, led by the outcome: how many entries were checked, what changed (one line each, in plain words), the removed memory text, PR links, any rule the code breaks, rules that a check now enforces or that two files both state (candidates for the owner to drop; the `learn` skill merges or hands them to a check only inside the change that adds a lesson), and at most one question when two owner decisions conflict. Add the follow-ups a repository asks for after a skill change (for example offering an updated account copy). A run that changed nothing says so in one line.

## Schedule

Monthly is enough for most projects. When the owner agrees, create one scheduled task per project that attaches its repositories and says: "Use the devkit:knowledge-refresh skill. Nobody is watching: do not wait for answers."
