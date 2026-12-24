---
name: goal-check
description: Have a fresh subagent review the real result against the owner's own words. Use before telling the owner that work is done, or before merging a change that is not light. It covers any deliverable, code or not (a PR, a document, a page, a setting, research).
---

# Goal check

Before you report "done" or merge, spawn one fresh subagent that has not seen the conversation. Give it three things: the owner's own words, quoted in full from their messages and never retold; the finish condition you wrote at the start; and where the result is (the diff, PR, file or link). Tell it to check the real result itself (run it, open it, read the value) and to report only what was asked and is missing or wrong, each item with its evidence. When the work began with a study note (`study_gate.py`), give it the note too: it says whether the pages teach how this kind of thing is made, and whether the result follows what the note says each source changes. It does not review style or suggest extras. Your own verdict does not count, because the author checks what was built and not what was asked. Fix what the subagent proves, then report to the owner, opening with anything it found asked for and still missing; a decision card sent with such a gap names it on the card. In claude.ai project threads the coordinator-checks plugin holds a message with attached outputs, one posted as a result after a push or merge, and once a decision card, until this skill was loaded and a subagent whose prompt quotes the owner's last message ran after it.
