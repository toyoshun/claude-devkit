---
name: goal-check
description: Have a fresh subagent review the real result against the owner's own words. Use before building on a plan or a way of choosing, before telling the owner that work is done, or before merging a change that is not light. It covers any deliverable, code or not (a PR, a document, a page, a setting, research).
---

# Goal check

Once the result is finished, before you say "done" or merge, spawn one fresh subagent that never saw the conversation: `devkit:goal-checker` (general-purpose where it is not offered or lacks a needed tool). Its prompt names [brief.md](brief.md) by full path (`~/.claude/skills/devkit/skills/goal-check/brief.md`) to follow, and gives:

- the owner's own words, quoted in full, never retold;
- the finish condition you wrote at the start;
- where the result is (PR, file, link), and your draft to the owner;
- the study note, when the work began with one (`study_gate.py`);
- a `Carry-over:` list with this session's log path (`~/.claude/projects/*/<session>.jsonl`, or `~/.claude/devkit-transcripts/`). One line per thing this work taught: a point the owner corrected, a step that went wrong or needed care, a step every later run now needs. Each names the file and words, or the check, that hold it now, or says `none` and why, as for a detail of this case.

A plan, a way of choosing or an instruction that later work is built on gets the same check before that work starts: a goal or limit the owner never set mostly comes in there.

Your own verdict does not count: the author checks what was built, not what was asked. Fix what the subagent proves and look at each repair yourself. Its repairs need no second goal check unless one remakes the result; new words from the owner need one. An addition it names is yours to judge: name its ground or make the smallest repair, never a new rule. `pstack-route` section 5 says where a lesson goes. Open the report with what it found asked for and still missing; a decision card names such a gap. Hooks hold a merge, and a result in a claude.ai project thread, until this skill was loaded and such a subagent ran after it, with the brief's path, the list and the owner's words (or message id) in the prompt itself.
