---
name: steady-production
description: Set up or run a line that makes the same kind of piece again and again (articles, videos, tracks, pages, characters) at a steady quality with nobody watching. Truth written first, a review that ends, owner send-backs turned into checks tried on refused and accepted pieces, fixes judged over 4 to 6 pieces. Use when a project starts making pieces repeatedly, when review does not end, or when the owner sends the same thing back twice.
---

# Steady production

The repository's `CLAUDE.md`, the project instructions and its own skills win where they differ. This skill gives the order of work; the repository's skill names the files and tools.

The line must run without a person; scheduled steps follow `unattended-run`. Where the owner judges finished pieces, that comes after it, and work goes on meanwhile up to the limit in section 6. A hold never waits for the owner.

The numbers come from two projects' records (articles, short videos). None is a controlled test.

## When not to use

A one-off piece or a fixed small set has no next piece to learn on. There, use only section 1 and the `goal-check` skill. One piece rebuilt many times, such as a character, also uses sections 3 and 4.

## 1. Write the truth before making

Write what the piece must agree with before making it:

- Facts: the source's words verbatim, their conditions, URL and date, one numbered row each.
- Spec: what can be measured (length, tempo, form, size).
- Plan: the one claim, the order of parts, each part's job.

A fresh reader that did not write the rows checks them against the sources once: Codex where the local `codex` command exists, otherwise Claude, never the paid Gemini API. The piece cites a row for each fact, and a script flags a fact with no row.

## 2. A review that ends

1. One full read, by readers that did not make the piece, in parallel. Each quotes the sentence or names the place it means, writes no replacement (the next reader would critique it), and puts its record in a file (`rules/thread-budget.md`).
2. One fix pass over all findings together. Write one line for each finding left unfixed.
3. From here only a script, a check against the written truth, or a reader's question that passed section 4 may block. Nobody hunts for new problems in the whole piece again; `goal-check` before reporting stays. Any other AI reader's opinion is advice, read once, and votes or agreement between readers never make it block.
4. A failed check gets one more fix and one more check. Then hold the piece with the cause, fix the cause (its truth, its plan, a script; an unattended run leaves skill and rule text to its report), and resume once. If it fails again, rebuild it once from the plan or drop it, and open one `improve` issue.

A script in the repository records these counts, so the session cannot miscount. Write it with the first piece.

Why: the same reader on the same text three times agreed on 31% of its flags. 71% of late findings sat on text an earlier fix had written. Two models agreeing still blocked a median of 6 sentences in each piece the owner had accepted. With this shape a piece took 14 reader calls instead of 33 to 72.

## 3. A send-back becomes a check where the mistake began

- Name the stage where it began: subject, plan, sources or making. 28 of 39 owner points began before the text. Fix that stage's step, not only the piece.
- First look for a rule that already said it: 8 of 18 complaints hit one. Then the gap is that nothing checked it, so add the check, not a rule. `pstack-route` section 5 says how text changes.
- Use a script where a script can see it, otherwise one yes/no question for a reader.

## 4. Try a check before it may block

Keep refused versions with the owner's words, and accepted versions. Run a new check on both. It must fail the refused ones for the owner's reason and pass the accepted ones. If it fails an accepted piece, move its bar or leave it as advice. One first bar failed the version the owner had accepted. Build toward 20 to 50 kept cases. A new check never reopens finished pieces.

Result: owner rounds per piece went from 13 on the first to 0 on the last five. The maker learned too.

## 5. Count, then judge over 4 to 6 pieces

- Count per piece what the owner sends back. A script's count of them is the line's signal in the `improve` charter.
- Judge a fix over the next 4 to 6 pieces, never after each one. After 2 pieces, a kind of mistake that had truly halved was called failed 43 to 48% of the time (simulation), and adjusting after every result adds variation.
- Delete a fix that fails, unless the same text is working for another kind. Of 77 fixes in one project 48 failed, most of them lines of advice to the maker.

## 6. Limit pieces in progress

Set a limit on pieces in progress and on pieces waiting for the owner (one project: 5 and 5). At the limit, start none and work on the line. Effect not measured.

## Unproven

- First-read findings per piece, facts left out, did not fall (22, 25, 25). The gain is in how review ends and what reaches the owner.
- A low owner count is weak proof: the owner may not have read closely.

## Failed, do not retry

- Re-check rounds until readers find nothing, and blocking when two readers flag the same sentence.
- Example-based AI reading (caught 22%). Scoring titles. Agreement of length-limited summaries.
- A ledger that only stores: 50 findings logged in a week, none became a rule.
- One new rule per complaint, and rules that nothing checks.

## Sources

- 20 to 50 cases from real failures: https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents
- Adjusting after every result adds variation (the funnel experiment): https://sites.ualberta.ca/~yreshef/orga432/print/funnel.html
