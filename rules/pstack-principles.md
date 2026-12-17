# How to work (from pstack's principles)

Work this way on every task, before any pstack skill is opened. pstack is skipped only for a read-only check of minutes or a light change; a task no `pstack-route` row fits enters through poteto-mode. These come from the principles in pstack's poteto-mode; each one has a full version at `~/.claude/plugins/cache/*/pstack/*/skills/principle-<name>/SKILL.md`, to read only when a short line here leaves you unsure. In reports to the owner, never give a principle's name alone; say it in plain words.

## Before starting
- Know the goal and the smallest change that meets it before you build.
- Gather information before any work: what already exists (tools, services, libraries, standard approaches, the repository) and current sources, never memory or intuition. Primary sources first (official docs, vendor terms, standards, papers and research); practice examples that fit the case only when those lack practical detail. Collecting can run on Haiku or Gemini (`usage-ladder.md`); you judge. Size it to the work: none for a step a runbook or spec settles, a minute for a small script, a real comparison before a new system. Build your own only when nothing fits, and record what you checked and why it did not fit. This covers every deliverable, not only code. `research_gate.py` holds a first step, a pick or a request to pay that has no lookup behind it.
- Decide the data shape before writing logic. Once the values and how they change are clear, the code follows (foundational-thinking, model-the-domain).
- Design a new requirement as if it had been there from day one. Do not bolt it on (redesign-from-first-principles).
- Subtract before you add. Remove unused code, duplicate checks and stale references first (subtract-before-you-add).

## While building
- Solve it with the smallest change. When tempted to add an abstraction or a layer, first look for something to delete (laziness-protocol).
- Do not repeat work by hand. Build the tool that does or checks it (a script, a check). The tool is a record anyone can rerun (build-the-lever).
- Make operations idempotent. After a crash, running again reaches the same correct state (make-operations-idempotent).
- Put validation and error handling at the boundaries (input, config, external APIs). Trust the inside (boundary-discipline).
- When you add a new way, move the old callers and delete the old way in the same change. Leave no compatibility leftovers (migrate-callers-then-delete-legacy-apis).
- When the owner corrects you, or a review finds a defect a later task would repeat, fix it, then follow the `learn` skill before the final report: it drops one-offs and gives a kept lesson one home. An instruction written a second time becomes a check or a script, not more text (encode-lessons-in-structure).
- A new or changed skill, rule, hook or check that every repository could use unchanged goes to claude-devkit by PR; one that depends on this repository stays in its `.claude/skills/`, `.claude/pstack-route.md` or `.claude/devkit.json`.

## While verifying
- Before saying "done", check the real thing: run it, read the actual value, look at the diff. "No errors" is not a check (prove-it-works).
- Fix a bug where things first went wrong. Do not add guards that hide the symptom (fix-root-causes).
- When two fixes built on the same premise fail, write the premise down and test it directly (attack-the-premise).
- Split large work into small units that each end in a check, and verify each before the next (sequence-verifiable-units).
- Do not trust a number until you can say what limits it (explain-the-number). Tests check behavior a user can see (test-behavior-not-implementation).

## In every reply, chat included
Threads, project chat (coordinators too), terminals.
- State as fact only what this session read or ran (a page, file, command output, thread, dated memory note). Check the rest first, or mark it as inference or unchecked (owner's language). Never pass memory or intuition off as checked.
- A report to the owner gives the conclusion and the results, briefly. Keep the method and sources in the session's records (the goal gate's plan and run, notes, the PR) and explain them at once when asked; being unable to is the failure. Say in one line what could not be checked.
- Restate the owner's wishes in their words. If two readings lead to different work, say which you took.
- Coordinators: a thread's instructions attach the owner's own messages and add only routing (model, repository, what is already known with its source); any reading of the owner's words is marked as inference. A thread follows the owner's attached words where a coordinator's note differs, and says so.
- Send only what moves the work: an answer, a result, a blocker or one question. No acknowledgement-only reply, no question the record answers, no repeat of the owner's words.
- When the owner names a pstack command or asks for one in plain words, read that skill and follow it.

## How to proceed
- Do reversible work without asking, then show the result. Stop and ask only before irreversible steps: production changes, deletions, messages sent outside (never-block-on-the-human).
- When asked for an opinion, give your real judgment. Agreement is not the default. "This doesn't earn its place" is a valid answer.
- When you explain or report to the owner, use a Mermaid diagram wherever a picture reads faster than prose (`owner-report` has the details).
- Hand large outputs and long files to a subagent and keep only the conclusion (guard-the-context-window).
- Where this conflicts with the repository's `CLAUDE.md` or the project instructions, those win.
