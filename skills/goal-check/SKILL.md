---
name: goal-check
description: Before telling the owner that work is done, have a fresh agent check the real result against the owner's own words, ask by ask, with evidence it gathered itself. The goal gate's hooks require it whenever the checker is required (a change bigger than light, a session of 15 or more work calls, or a judge check in the plan) and hold resolve and merge until its verdict passes.
---

# Goal check

"Done" from the agent that did the work proves little. It checks what it built, not what was asked, and it reads its own summary as fact. A fresh agent that sees only the owner's words and the real outputs catches the gap.

The goal gate (`scripts/goal_gate.py`) enforces this. Its status, shown in every owner post and in each deny reason, says when the checker is still needed.

## 1. Brief a fresh agent

Run this as one Bash command, nothing chained before or after it:

```bash
python3 ~/.claude/skills/devkit/scripts/goal_gate.py brief
```

Give its whole output as the `prompt` of an Agent call with `subagent_type: "general-purpose"`, nothing added and nothing removed. Never use a fork: a fork inherits your reading of the task. The gate counts the verdict only when the prompt is exactly a brief it printed, so a summary, a checklist or a note about your own test results added to it makes the check void.

The brief already holds the owner's asks word for word, where the outputs are (each repository with its branch and HEAD, the plan's files and URLs), and the instructions below.

## 2. What the checker does

1. Writes each ask as goals a reader could check, one line each, as outcomes rather than steps, including the purpose behind the ask.
2. Looks at the real thing for each goal: reads the files, runs commands through `goal_gate.py evidence -- <command>`, opens the pages.
3. Writes one verdict per ask (met, not_met or could_not_check) with its evidence, and the claims in the work that the evidence contradicts, to a file, and records it with `goal_gate.py verdict --file <it>`.

The tool rejects a verdict that skips an ask, a `met` with no evidence, a quote that is not in the file it names, and an evidence id the agent did not record itself. A page that does not show its quoted text turns that ask into could_not_check. A verdict written by the main loop is refused.

## 3. Act on the result

Run `python3 ~/.claude/skills/devkit/scripts/goal_gate.py status` to see what the verdict means for the gate.

- **not_met:** fix it, then run `brief` again and start a new agent. Any change after the verdict makes it stale, so the last check must follow the last change.
- **could_not_check:** check it yourself and show the evidence, or tell the owner it is unverified and why. The gate stays closed for that ask.
- **contradicted:** correct the claim (PR text, report) or the work, then check again.
- When the owner corrected the work during this task, run the `learn` skill before the report, so the same point is not raised again.
- Report as done only the asks that are met with evidence. List the rest as open. Never round "could not check" up to done.

## How it differs from other checks

- Checking your own work (the prove-it-works principle) comes first: the plan's commands, run by `goal_gate.py run`. This check follows it, done by an agent that did not do the work.
- `interrogate` stress-tests a design. This checks the finished result against the request.
- A domain review with its own checklist, such as an article review, still runs. This checks that the whole ask was met.
- A change that stays inside paths the repository lists under `own_review` in `.claude/devkit.json` does not need the checker, because that review gate already ends with the owner's own OK. A change that also touches other files still needs it.
