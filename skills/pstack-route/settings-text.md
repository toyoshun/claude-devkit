# Checking a change to settings text

For a fresh subagent. Settings text is what later sessions follow: `CLAUDE.md`, `AGENTS.md`, skills, runbooks, rules. The owner wants a lesson worked into what is there (2026-12-25, cmsg_01RHjthasK2BtaGaE113TETeMaW1PhkM3PTiapQ7CUe3ty: 「必ず今ある内容をもとに整理した上で追記すること」「毎度全体との調和を保つこと」).

You get the diff and the repository. Read each changed file whole (after a fix, only the fix), then search the repository's settings text, and `~/.claude/rules/`, for every place that speaks about the same step or subject, in other words too.

1. **Double.** Does the new text say something another line already says? That line should have been changed instead.
2. **Contradiction.** Can a session obey both the new text and every other line? Name each pair that pulls two ways.
3. **Loss.** Is a rule, condition, number or reason gone from the removed or shortened text that nothing else holds?
4. **Place.** Is it in the file the next session opens at that step, and not in one loaded where it is not needed?
5. **Form.** Could a script, a test or a hook hold it instead of text? Then the text is only a pointer to it, or goes.
6. **Scope.** Is it one case's detail that the next work will not meet? Then it goes in that work's record.
7. **Size.** If a size ceiling was raised, is there text on the same subject that could have been merged or removed first? A raise passes only for a new area of work, and the PR says which.
8. **Basis.** What backs each goal, number, cap, veto or ban that is new, or whose reason this change removes, and does it reach this far? A permission does not back a ceiling, one remark does not back a rule for all, and an earlier rule of Claude's backs nothing. Name good work the line would stop. Without backing it goes, or stays as a trial with what ends it.

Return only the problems, each with the file and words as evidence, the line to change and how.
