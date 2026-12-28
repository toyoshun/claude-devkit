---
name: goal-check
description: Have a fresh subagent review the real result against the owner's own words. Use before building on a plan or a way of choosing, before telling the owner that work is done, or before merging a change that is not light. It covers any deliverable, code or not (a PR, a document, a page, a setting, research).
---

# Goal check

Before you report "done" or merge, spawn one fresh subagent that has not seen the conversation. Its prompt tells it to follow [brief.md](brief.md), by full path (`~/.claude/skills/devkit/skills/goal-check/brief.md`), and gives:

- the owner's own words, quoted in full from their messages and never retold;
- the finish condition you wrote at the start;
- where the result is (the diff, PR, file or link), and the message you are about to send the owner;
- the study note, when the work began with one (`study_gate.py`);
- a `Carry-over:` list with this session's log path (`~/.claude/projects/*/<session>.jsonl`, or `~/.claude/devkit-transcripts/`). One line per thing this work taught the next one: a point the owner corrected, a step that went wrong or needed care, a step every later run now needs. Each names the file and words, or the check, that hold it now, or says `none` and why, such as a detail of this case only.

A plan, a way of choosing or an instruction that later work is built on gets the same check before that work starts: a goal or limit the owner never set mostly comes in there.

Your own verdict does not count, because the author checks what was built and not what was asked. Fix what the subagent proves. An addition it names is yours to judge, as some do not hold: name its ground or make the smallest repair, never a new rule. Put a lesson it found where `pstack-route` section 5 says. Then report to the owner, opening with anything it found asked for and still missing; a decision card sent with such a gap names it on the card. Hooks hold a merge, and a result in a claude.ai project thread, until this skill was loaded and such a subagent ran after it, with the brief's path, the list and the owner's words (or the message id) in the prompt itself, not in a file it points to.
