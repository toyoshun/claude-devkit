---
name: goal-check
description: Before telling the owner that work is done, have a fresh agent check the real result against the owner's own words, ask by ask, with evidence it gathered itself. The goal gate's hooks require it whenever the checker is required (a change bigger than light, a session of 15 or more work calls, a judge check in the plan, an eval check, or any ask excused as not a request) and hold resolve and merge until its verdict passes.
---

# Goal check

"Done" from the agent that did the work proves little. It checks what it built, not what was asked, and it reads its own summary as fact. A fresh agent that sees only the owner's words and the real outputs catches the gap.

The goal gate (`scripts/goal_gate.py`) enforces this. Its status, shown in every owner post and in each deny reason, says when the checker is still needed.

## 1. Brief a fresh agent

First, `status` must not say 未計画 or 結果が古い: if it does, run `goal_gate.py plan` or `goal_gate.py run` first. Then run this as one Bash command, nothing chained before or after it:

```bash
python3 ~/.claude/skills/devkit/scripts/goal_gate.py brief
```

Give its whole output as the `prompt` of an Agent call with `subagent_type: "general-purpose"`, nothing added and nothing removed. Never use a fork: a fork inherits your reading of the task. The gate counts the verdict only when the prompt is exactly a brief it printed, so a summary, a checklist or a note about your own test results added to it makes the check void. Start the agent yourself, not from a subagent. If `status` still says 別の目の確認が要る after the agent replies, the prompt did not match: run `brief` again and pass the new output.

The brief already holds the owner's asks word for word, where the outputs are (each repository with its branch and HEAD, the plan's files and URLs), and the instructions below.

## 2. What the checker does (the brief tells it; you do nothing here)

1. Writes each ask as goals a reader could check, one line each, as outcomes rather than steps, including the purpose behind the ask.
2. Looks at the real thing for each goal: reads the files, follows the repository's `verify-*` skill when the brief lists one, runs commands through `goal_gate.py evidence --cwd <dir> -- <command>`, opens the pages.
3. Writes one verdict per ask (met, not_met or could_not_check) with its evidence, and the claims in the work that the evidence contradicts, to a file, and records it with `goal_gate.py verdict --file <it>`.

The tool rejects a verdict that skips an ask, a `met` with no evidence, a quote that is not in the file it names, and an evidence id the agent did not record itself, and a `met` that cites any command that exited non-zero (a check that something is absent is written to exit 0, such as `sh -c '! grep -q X file'`). A page that does not show its quoted text turns that ask into could_not_check. A verdict written by the main loop is refused.

## 3. Act on the result

Run `python3 ~/.claude/skills/devkit/scripts/goal_gate.py status` to see what the verdict means for the gate.

When all checks together run longer than one Bash call allows, run them goal by goal with `goal_gate.py run --goal <n>`; results of other goals stay while the files are unchanged since they ran.

- **not_met:** fix it, run `goal_gate.py run` again, then `brief` again and start a new agent with the new output. Any file change after `run` or after the verdict makes both stale (committing does not), so the order is always change, `run`, `brief`, agent.
- **could_not_check:** remove what blocked the checker (add the output's path under `artifacts` in the plan, make the page reachable), then `brief` and a new agent. Your own check does not open the gate. If it cannot be made checkable, leave merge and resolve denied and tell the owner which ask is unverified and why.
- **contradicted:** correct the claim (PR text, report) or the work, then check again.
- When the owner corrected the work during this task, run the `learn` skill before the report, so the same point is not raised again.
- Report as done only the asks that are met with evidence. List the rest as open. Never round "could not check" up to done.

## Evaluations are fixed before results

When work evaluates, scores or compares anything, the comparison counts only if its criteria were written down first. Comparing old against new with no written criteria is a rigged contest, and one Opus judge alone is not trusted. So the plan holds an `eval` check:

```json
{"kind": "eval", "criteria": "/abs/criteria.json", "results": {"gpt": "/abs/gpt.json", "opus": "/abs/opus.json"}}
```

The criteria file is `{"criteria": [{"name", "definition", "why_it_matters", "grounds"}]}`, every field a non-empty string: the definition makes the criterion explicit, `why_it_matters` says why measuring it means something, and `grounds` names a source a reader can check. There are at least two judges, one of them GPT (a key starting with `gpt`). For example, to pick between two article titles, write a criterion such as "a reader can say what the article answers from the title alone", grounded in the search engine's title guidance, plan it, and only then have GPT and Opus each write their result file. Write the criteria file and the result files outside any repository and `/mnt/project-files` (the scratchpad): the gate denies a repository edit until the plan exists, and `plan` needs the criteria file to exist. A score's form is yours to choose, such as a number per option with a one-line reason; the gate checks only that every criterion has one, so add a cmd check that reads the scores (for example a script that tallies them).

`plan` pins the criteria by hash, gives the check a random nonce and prints the shape each result must have. Each judge runs after the plan and writes a JSON object with that `nonce`, the `criteria_sha` and `scores`, holding a score under every criterion's name; a result written before the plan cannot carry the nonce. `plan` refuses a new or changed check whose result files already exist (an unchanged check keeps its nonce when `plan` runs again, for example to add a goal), and once any result exists for an ask, it refuses other criteria for that ask even under new result paths, so the criteria cannot be changed to fit the results; changing them takes a new owner message. Each judge needs its own result path. `run` passes the check only while the criteria are unchanged and every result carries the nonce, the hash and all scores. An eval check always needs the checker, even inside `own_review`. The checker reads the criteria and every result, and confirms from a log or the output of the GPT call that GPT wrote the gpt result; with no such record the ask is could_not_check. So save the GPT call's raw output or log to a file and list its path under `artifacts` in the plan, which is the only way the checker finds it. Reach GPT by the repository's own route (its GPT script, or the `codex:codex-rescue` subagent on the Mac); when none is reachable, stop and tell the owner, and never file another model's answer under the `gpt` key. The checker marks an ask not_met when it is served by a comparison that has no eval check.

## How it differs from other checks

- Checking your own work (the prove-it-works principle) comes first: the plan's commands, run by `goal_gate.py run`. Every goal needs at least one such machine check (a cmd check: a linter, a test or a script; an `eval` check alone does not count, because it checks only the results' shape), because a tool gives the same answer on every run and an AI judge does not; `plan` refuses a goal checked only by a judge, and a command that always passes, such as `true` or `echo ok`. This check follows it, done by an agent that did not do the work.
- `interrogate` stress-tests a design. This checks the finished result against the request.
- A domain review with its own checklist, such as an article review, still runs. This checks that the whole ask was met.
- A change that stays inside paths the repository lists under `own_review` in `.claude/devkit.json` does not need the checker, because that review gate already ends with the owner's own OK, unless the plan has an eval check or excuses an ask as not a request. A change that also touches other files still needs it.
